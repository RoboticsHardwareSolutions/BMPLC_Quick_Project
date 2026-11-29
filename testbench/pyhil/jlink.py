"""J-Link DLL dialog boxes off for every pylink.JLink in the process.

bmlab_toolkit.JLinkProgrammer never calls pylink's disable_dialog_boxes(), so on an unattended HIL host the J-Link DLL
pops up windows (firmware update offer, device selection, flash progress) that wait for someone to click them.
The commands go straight to the DLL and work before open(), so they are sent right after JLink() is created.
"""

from __future__ import annotations

import functools

import pylink

_patched = False
_multi_emulator_patched = False


def disable_jlink_dialogs() -> None:
    """Patch pylink.JLink.__init__ to call disable_dialog_boxes(). Idempotent."""
    global _patched
    if _patched:
        return

    original_init = pylink.JLink.__init__

    @functools.wraps(original_init)
    def init_without_dialogs(self, *args, **kwargs):
        original_init(self, *args, **kwargs)
        try:
            self.disable_dialog_boxes()
        except Exception:  # an older DLL without these commands: keep working, with dialogs
            pass

    pylink.JLink.__init__ = init_without_dialogs
    _patched = True


def avoid_multi_emulator_prompt() -> None:
    """Patch bmlab_toolkit.JLinkProgrammer.connect_target() to drop its blind `self._jlink.open()`
    (no serial) before reopening with the right one.

    With exactly one J-Link attached that blind open() is harmless -- there's only one emulator to
    pick. With two or more attached (e.g. this HIL stand's BMPLC_XL *and* BMPLC_M connected at
    once, see test_usb_bridge_can_bridge_hal_load.py), the underlying J-Link DLL can't resolve the
    ambiguity itself and pops its native "select emulator" window -- a dialog
    disable_jlink_dialogs()/disable_dialog_boxes() does NOT cover, since it's raised directly by
    open() rather than by one of the commands disable_dialog_boxes() suppresses. Opening straight
    with `serial_no=` (confirmed on real hardware with two J-Links attached: no dialog, connects
    immediately) is what the original code should have done. Idempotent; safe to call even when
    only one emulator is ever attached.

    Also drops the original's `temp_jlink = pylink.JLink()` thrown away right after calling
    `connected_emulators()` on it, in favor of calling `connected_emulators()` on `self._jlink`
    itself before opening it. Confirmed on real hardware (two J-Links attached): a second
    `pylink.JLink()` object alive at any point in the process -- even briefly, even never
    opened -- corrupts something in the underlying DLL's shared state such that `self._jlink`'s
    own later `open()`/`connect()`/`close()` calls can then segfault the interpreter. One
    `pylink.JLink()` object for the whole process lifetime is the only combination that was
    reliably crash-free in that same test.
    """
    global _multi_emulator_patched
    if _multi_emulator_patched:
        return

    from bmlab_toolkit import JLinkProgrammer

    original_connect_target = JLinkProgrammer.connect_target

    @functools.wraps(original_connect_target)
    def connect_target_single_open(self, mcu=None):
        if not self._serial or self._ip_addr:
            # No specific serial (first-available) or IP-based connection: not the ambiguous case
            # this patch exists for, defer to the original implementation unchanged.
            return original_connect_target(self, mcu=mcu)

        try:
            emulators = self._jlink.connected_emulators()  # same object, not a second pylink.JLink() -- see docstring
            found = any(emu.SerialNumber == self._serial for emu in emulators)
            if not found:
                available = [emu.SerialNumber for emu in emulators]
                self.logger.error(f"Device {self._serial} not found. Available: {available}")
                return None

            self.logger.info(f"Opening JLink with serial: {self._serial}")
            try:
                self._jlink.open(serial_no=self._serial)  # no blind open() first -- see docstring above
            except Exception as e:
                self.logger.error(f"Failed to open JLink with serial {self._serial}: {e}")
                return None

            self._jlink.set_tif(pylink.enums.JLinkInterfaces.SWD)
            if not self._jlink.opened():
                self.logger.error("Failed to open JLink")
                return None

            if mcu:
                self.logger.info(f"Connecting to specified MCU: {mcu}")
                self._jlink.connect(mcu)
                self._mcu = mcu
            else:
                detected_mcu = self.detect_target()
                self._mcu = detected_mcu or "Cortex-M4"
                self._jlink.connect(self._mcu)

            self.logger.info(f"Connected to {self._mcu}")
            return self._mcu
        except Exception as e:
            self.logger.error(f"Connection error: {e}")
            return None

    JLinkProgrammer.connect_target = connect_target_single_open
    _multi_emulator_patched = True
