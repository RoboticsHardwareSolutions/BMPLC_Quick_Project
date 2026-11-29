- README в core давно протух
- Проверить почему такой низкий throughput в SLCAN 
   Generous floor: catches a severe regression (e.g. throughput silently halved), not a tight target.
      assert fps_device > 50, f"usb->device throughput collapsed: {fps_device:.0f} fps"
      assert fps_usb > 50, f"device->usb throughput collapsed: {fps_usb:.0f} fps"
- Cоздать кастомную проишвку для SLCAN CANable с целью сформировать реальный тестер скорости SLCAN и проверки real time 
- проверить результат тестов многократных в корне проекта 
- __FILE__ of rhs_assert / runit relative to the repo: shorter strings in the flash  add_compile_options(-fmacro-prefix-map=${CMAKE_SOURCE_DIR}/=)

- rhs_hal_i2c.c это ад летящий на крыльях ночи надо что то придумать с инициализацией GPIO
- добавить rlibhelper и отформатировать весь код 
- переделать стили страницы с IO 
- заменить все вызовы где уместно с printf на RLOG это создаст гарантированно потокобезопасный вывод данных что важно для проведения тестов ! когда вывод может быть нарущен
- Если в сабмодулях есть diff то писать это при выводе
- Удалить old_gpio ото всюду после завершения покрытия тестами 
- set(RHS_TEST_EEPROM OFF) - для XL выключен и не проверен ! 
- удалить deprecated option из rhs.cmake 

- [done] разделить user_tests на несколько отдельных прошивок (TEST_PROFILE=core/can/usb,
  toolchains/test_profile.cmake) + отдельный workflow hil (.github/workflows/hil.yml) +
  локальный раннер (Taskfile.yml, go-task) — см. README.md "Test profiles (TEST_PROFILE)
  and the local task runner"

  Режим Bridge на остальных интерфейсах/платах на реальных устройствах проверим позже на стенде:
  - can Bridge на G0B1 (FDCAN1 PB8/PB9) с адаптером стенда [iface.canbus]
  - драйвер rhs_hal_fdcan.c для G0B1: прием/передача, IRQ TIM16_FDCAN_IT0, SCE (bus-off, error passive), битрейты от PCLK1
  - rs232/rs485 Bridge на XL и M с адаптерами [iface.rs232] / [iface.rs485], смена baud из line coding хоста —


- [done] запусти полный набор тестов 5 раз с сохранением результата в файл в корне проекта
  — `task test:matrix:repeat COUNT=5` (пишет test-matrix-results.md)






- 


  



