

### Критично для надёжности ПЛК
- [ ] Добавить сторожевой таймер (IWDG/WWDG) — сейчас его нет вообще ни на одной плате
- [ ] Реализовать weak-хук `rhs_crash_action` (сейчас не реализован нигде) — без него при крэше выходы/IO не переводятся в безопасное состояние



### Логирование / гонки



### SLCAN / USB-bridge
- [x] Флаг переполнения SLCAN никогда не сбрасывается: `device_rx_drops` в `usb_bridge_can.c` инкрементируется, но не обнуляется, а проверка `!= 0` взводила `SLCAN_STATUS_DATA_OVERRUN` при каждом RX-событии навсегда после первой же потери кадра — **исправлено 2026-11-29**: добавлено поле `device_rx_drops_seen` в `UsbBridgeCan`, `can_on_events()` сравнивает `bridge->st.device_rx_drops` с ним, а не с `0` (`usb_bridge_can.c:304-310`). Регрессионный тест `test_data_overrun_flag_not_latched_forever` (`test_usb_bridge_can_bridge_hal_load.py`) провоцирует реальное переполнение 32-глубокой `rx_queue` (HAL-генератор флудит ~180000 кадров, пока хост намеренно не читает `plc_bus` — `usb_bridge_cdc_write()`'s 100мс таймаут флаша стопорит дренаж очереди, см. `usb_bridge.c:107-128`) и проверяет, что `F`-флаг `DATA_OVERRUN` взводится один раз и не перевзводится на следующих RX-событиях без новых потерь. Проверено на обеих версиях прошивки: без фикса тест падает именно на этой проверке, с фиксом — проходит
- [ ] `can_send_frame` в `usb_bridge_can.c` делает `rhs_delay_ms(1)` в цикле ретраев при занятых TX-mailbox — **измерено на реальном стенде (2026-11-29, `test_usb_bridge_can_bridge_hal_load.py` + существующий `test_usb_bridge_can_bridge_stress.py`): НЕ является throughput-узким местом на практике.** `usb state` после прогона python-can burst (usb→device, тот самый путь с этим ретраем) показывает `tx errors: 0` — ни разу лимит `CAN_TX_RETRIES=10` не был исчерпан; а `fps` usb→device и device→usb в `test_throughput_across_bitrates` **идентичны** на каждом битрейте (2724/2724 на 500к, 3257/3257 на 1М), хотя device→usb не содержит этого ретрая вовсе — значит общий потолок задаёт темп python-can/host-CDC цикла, а не прошивка. HAL-генератор (`can_hal txflood`, второй борт по J-Link, без USB-CDC на стороне источника) независимо подтвердил: device→usb путь держит ~20000 fps с нулевыми потерями на 1Мбит. Сам баг (1мс сон вместо TX-complete семафора) остаётся дефектом кода и источником необоснованной задержки в худшем случае, но чинить его ради throughput сейчас не нужно — оставлено как есть

### CLI

- [ ] `cli_getc` спит 10мс на каждый символ — ограничивает ввод по RTT, замедляет pytest
- [ ] `char c = getchar()` в `cli.c` — `int` обрезается до `char`, теряется различение EOF

### Сборка / CMake
- [ ] `../Core/Inc` в `thirdparty/CMakeLists.txt` и `thirdparty/rhs/CMakeLists.txt` — реальный путь `core/inc` (регистр), сейчас работает только благодаря глобальному `include_directories`
- [ ] `-Ofast` в Release/RelWithDebInfo (`toolchains/common.cmake`) включает `-ffast-math` — заменить на `-O2`/`-Os` для надёжности АЦП/регуляторов
- [ ] Добавить `-Wall -Wextra` на уровне проекта — сейчас предупреждения никто не видит
- [ ] `applications.c` в `rhs.cmake` перезаписывается через `file(WRITE)`/`file(APPEND)` при каждом configure — пересобирается каждый раз; перейти на `file(GENERATE)`
- [ ] Циклическая зависимость `target_link_libraries(rhs PUBLIC ${PROJECT_NAME})` ↔ главный таргет линкует `rhs`
- [ ] При смене `PLC_TYPE` в уже настроенной сборке toolchain-файл остаётся старым — добавить проверку/предупреждение в CMake
- [ ] Удалить мёртвую ветку `STM32F405/407` в `main.c` — ни один toolchain её не использует

### io_hub / testbench
- [ ] `io_hub` слушает `0.0.0.0:8080` без авторизации по умолчанию — переключить дефолт на `127.0.0.1`
- [x] При ДВУХ одновременно подключённых J-Link (например PLC_M + PLC_XL для `test_usb_bridge_can_bridge_hal_load.py`) `bmlab_toolkit.JLinkProgrammer` падает: слепой `self._jlink.open()` без serial внутри `connect_target()` вызывает нативный GUI-диалог выбора эмулятора (не подавляется `disable_dialog_boxes()`), а временный `pylink.JLink()` для энумерации — отдельный, живущий рядом с уже открытым — ломает его и сегфолтит процесс. Исправлено в `testbench/pyhil/jlink.py::avoid_multi_emulator_prompt()` (открывает сразу по serial через уже существующий объект, без второго `pylink.JLink()`). Дополнительно: эта версия J-Link DLL вообще не поддерживает два одновременно ОТКРЫТЫХ соединения в одном процессе — второй борт поэтому ведётся из отдельного OS-процесса (см. `can_hal_generator_proc.py`)
- [x] `PWR_PLC_M`/`PWR_PLC_XL` coils, похоже, не управляют реальным питанием борта в текущей разводке стенда — J-Link и прошивка полностью доступны при одном только `USB_PLC_<X>` (подтверждено 2026-11-29 чтением CPUID через J-Link). Стоит перепроверить разводку/назначение этих coils, если они нужны для чего-то ещё

### Стенд: уточнение по адаптеру `[iface.canbus]`
- [x] Адаптер CANable 2.0 на стенде (Location ID `0x02110000`) прошит штатной `github.com/normaldotcom/canable2.git` (Openlight Labs, STM32G431, с CAN-FD) — **не** `RoboticsHardwareSolutions/canable-fw`, как иногда упоминалось устно; если потребуется дальше что-то форкать/модифицировать под этот адаптер — форкать именно `normaldotcom/canable2`

### SLCAN / USB-bridge: покрытие ошибок шины
- [x] До 2026-11-29 обработка/репортинг ошибок шины (`SLCAN_STATUS_BUS_ERROR`, бит 7 команды `F`) и продолжение работы bridge после ошибки не были покрыты тестами вообще — `test_bus_off_via_duplicate_id`/`test_tx_mailbox_overflow`/`test_rx_queue_overflow` (`user_tests/can_hal_test/testbench/test_can_hal.py`) проверяют тот же механизм, но напрямую через `rhs_hal_can`/`can_hal` RTT CLI, в обход usb_bridge/SLCAN; `test_status_no_bus_errors` (`test_usb_bridge_can_app.py`) проверяет только отсутствие ошибок в App-режиме, где физический CAN не стартует вообще. **Добавлен** `test_bus_error_reported_and_recovers_via_slcan` (`test_usb_bridge_can_bridge_hal_load.py`): BMPLC_M генерирует duplicate-ID коллизию (тот же приём, что и в `test_bus_off_via_duplicate_id`, но через bridge, а не HAL) — подтверждает, что `F` реально взводит `BUS_ERROR` на настоящей ошибке шины (а не только `DATA_OVERRUN`/`RX_FULL`), и что bridge продолжает пересылать кадры нормально после восстановления (ABOM)

### Документация и прочее
- [ ] Починить примеры в README: `struct NewApp` без `typedef`, не компилируется как `NewApp*`; нет `#include <stdlib.h>` там, где используется `malloc`; `cli_add_command("new_test", new_test, NULL)` — не хватает первого аргумента `Cli*`
- [ ] README утверждает, что `BMPLC_M` — дефолт; в коде (`CMakeLists.txt`) дефолт `BMPLC_XL` — привести в соответствие; исправить опечатку «Firmaware»
- [ ] README в core давно протух
- [x] Проверить почему такой низкий throughput в SLCAN — **сделано 2026-11-29**, см. `user_tests/usb_bridge_test/testbench/test_usb_bridge_can_bridge_hal_load.py` и раздел SLCAN/USB-bridge выше. Вывод: низкий fps в `test_throughput_default_bitrate`/`test_throughput_across_bitrates` — артефакт темпа python-can/двух USB-CDC хопов на хосте, не ограничение прошивки bridge или адаптера стенда. Порог `fps > 12` оставлен как есть (щедрый, ловит только явную регрессию) — поднимать до 50 не нужно, так как сам тест всё ещё измеряет host-ограниченный путь, а не реальный потолок устройства (для него теперь есть отдельный `test_usb_bridge_can_bridge_hal_load.py`)
  - 9.5% потерь device→usb в `test_throughput_default_bitrate` (19/200) при одновременной двусторонней отправке — похоже на артефакт host-гарнеса (python-can recv на двух портах из одного потока), а не баг прошивки: та же самая цепочка device_rx→usb_tx при HAL-генераторе отдаёт 5000/5000 без потерь на том же битрейте
- [x] Создать кастомную прошивку для SLCAN CANable с целью сформировать реальный тестер скорости SLCAN и проверки real time — **оценено 2026-11-29, решение: НЕ требуется.** Уточнение: адаптер на стенде (`[iface.canbus]`, Location ID `0x02110000`) — это не `RoboticsHardwareSolutions/canable-fw`, а штатная `github.com/normaldotcom/canable2.git` (Openlight Labs, STM32G431, с CAN-FD); обе прошивки устроены похоже (суперцикл + один `cdc_transmit()`/кадр, без DMA/батчинга). Вместо форка прошивки адаптера для тестера скорости используется уже имеющийся в репозитории механизм: второй борт (PLC_M, `can_hal txflood`, см. `user_tests/can_hal_test/target/can_hal_test.c`) как детерминированный wire-rate генератор по J-Link/RTT, без какого-либо USB-CDC на стороне источника. Изолированное измерение (`test_canable_adapter_isolated_ceiling`) показало: сам адаптер стенда держит ~20000 fps с нулевыми потерями на 1Мбит классических кадров DLC=0 — не уже узкое место, модифицировать его нет смысла
- [ ] `__FILE__` of rhs_assert / runit relative to the repo: shorter strings in the flash — `add_compile_options(-fmacro-prefix-map=${CMAKE_SOURCE_DIR}/=)`
- [ ] rhs_hal_i2c.c это ад летящий на крыльях ночи, надо что-то придумать с инициализацией GPIO
- [ ] Добавить rlibhelper и отформатировать весь код
- [ ] Переделать стили страницы с IO
- [ ] Если в сабмодулях есть diff, то писать это при выводе
- [ ] Удалить old_gpio ото всюду после завершения покрытия тестами
- [ ] `set(RHS_TEST_EEPROM OFF)` — для XL выключен и не проверен
- [ ] Удалить deprecated option из rhs.cmake
- [ ] Переименовать папки user_apps / apps / user_test / tests
- 
