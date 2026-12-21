# HP / Agilent 4263A/B Option Unlocker Script
# Near Far Media - v1.2.0 20261221
# License: MIT - https://opensource.org/license/MIT

import argparse  # For command-line options
import os        # For the backup file's folder
import re        # For checking the serial number
import sys       # For exit
import time      # For sleep

inst = None          # The instrument, once it is open
keys_locked = False  # True while the front panel keys are locked
writing = False      # True from the first word written until the read-back has passed


def ask(prompt):
    # Ask a question. Keys pressed before it appeared are thrown away first, so an
    # impatient ENTER during a wait cannot answer a question nobody has read yet
    try:
        try:
            import msvcrt  # Windows
            while msvcrt.kbhit():
                msvcrt.getwch()
        except ImportError:
            import termios  # Linux and macOS
            termios.tcflush(sys.stdin, termios.TCIFLUSH)
    except Exception:
        pass  # The input is not a keyboard (a pipe, say), so there is nothing to throw away
    return input(prompt)


def lock_keys():
    # Lock the front panel keys while the option data is written and checked
    global keys_locked
    keys_locked = True  # Set first, so the unlock is still tried if this command fails part way
    inst.write(":SYST:KLOC ON")


def unlock_keys():
    # Give the front panel keys back. Called on every way out once they are locked
    global keys_locked
    if keys_locked:
        keys_locked = False
        try:
            inst.write(":SYST:KLOC OFF")
        except BaseException as e:  # Ctrl+C too: the user may give up on a meter that has stopped answering
            print("The front panel keys could not be unlocked.")
            print("Switching the instrument off and on unlocks them.")
            if not isinstance(e, Exception):
                raise


def pause_on_crash(exc_type, exc, tb):
    # The last stop for Ctrl+C and for any error that is not handled further down
    stopped = issubclass(exc_type, KeyboardInterrupt)
    must_read = writing or keys_locked  # What follows has to stay on screen
    if stopped:
        print("\nStopped by Ctrl+C.")
    else:
        sys.__excepthook__(exc_type, exc, tb)  # Show the error
    if writing:
        print("The option codes may be only partly written.")
        print("Run the script again to write them in full.")
    try:
        unlock_keys()
    except BaseException:
        pass  # Ctrl+C again while unlocking: unlock_keys has already said what to do
    if must_read or not stopped:
        # Wait: a double-clicked window would otherwise just vanish
        try:
            if stopped:
                input("\nPress ENTER to exit.")
            else:
                input("\nThe script stopped on an unexpected error (see above).\nPress ENTER to exit.")
        except (EOFError, KeyboardInterrupt):
            pass


sys.excepthook = pause_on_crash

parser = argparse.ArgumentParser(description="Enable options 001 and 002 on an HP/Agilent 4263A/B.")
parser.add_argument("resource", nargs="?",
                    help="VISA resource string, e.g. GPIB0::17::INSTR or TCPIP::e5810a::gpib0,17::INSTR "
                         "(default: auto-discover GPIB devices)")
parser.add_argument("--backend", default="",
                    help='PyVISA backend, e.g. "@py" for pyvisa-py (default: system VISA library)')
args = parser.parse_args()
if "::" in args.backend:
    # PowerShell drops a bare @py, and the VISA address then lands here instead
    parser.error('--backend needs a value such as "@py" (keep the quotes), but got a VISA address')

try:
    import pyvisa  # For GPIB
except ImportError:
    print("PyVISA is not installed. Install it with:  python -m pip install pyvisa")
    ask("Press ENTER to exit.")
    sys.exit(1)

print("---------------------------------------------------")
print("|    HP / Agilent 4263A/B Option Unlocker Script  |")
print("|        Near Far Media - v1.2.0 20261221         |")
print("---------------------------------------------------\n")
print("This script will automatically enable options 001")
print("and 002 on your HP / Agilent 4263A or 4263B LCR Meter.\n")
print("Ensure you have 'Keysight IO Libraries Suite' installed")
print("if using a 82357B USB-GPIB adapter, or the National")
print("Instruments 'NI-VISA' and 'NI-488.2' software packages")
print("installed if using an NI GPIB-USB-HS adapter.")
print("Other GPIB adapters may work, but I didn't check.")
print("Python 3 and PyVISA must also be installed.")
print("Ensure the 4263A/B is powered on, connected to the PC")
print("and visible in the respective software package.\n")
print("NOTE: If the 20kHz output doesn't work, your instrument")
print("probably needs that range calibrated. The 4263A/B")
print("Service Tool does that adjustment:")
print("github.com/JaredCabot/HP-Agilent-4263A-4263B-Service-Tool\n")
ask("Press ENTER to continue.\n")

rm = pyvisa.ResourceManager(args.backend)
if args.resource:
    resources = [args.resource]
    target_interface = ''  # User named the device explicitly; don't filter by interface
else:
    resources = rm.list_resources()
    target_interface = 'GPIB'  # Interface to search for
    print("Discovered {} devices".format(len(resources)))
    print(f"{resources}")
    print("Ignoring non-GPIB devices\n")

# Variables for our search loop:
target_device_id = '4263'  # Instrument to search for
is_found = False            # Whether or not the instrument is found
inst_id = None              # Instrument (if found)

# Loop through the list of GPIB devices. A second pass, only if the first one
# finds no 4263, sends a device clear to the devices that did not answer: some
# units answer nothing, *IDN? included, until they have had one
candidates = [name for name in resources if target_interface.upper() in name.upper()]
silent = []  # Devices that opened but did not answer

for clear_first in (False, True):
    if clear_first:
        if not silent:
            break
        print(f"No {target_device_id} answered. Some units answer nothing until they have")
        print("had a GPIB device clear. These did not answer:")
        for name in silent:
            print(f"  {name}")
        print("A device clear resets a device's GPIB input and output and stops a")
        print("command it is part way through. Answer n if one of these is another")
        print("instrument that should be left alone.")
        if ask("Send them a device clear and ask again? [Y/n]: ").strip().lower() not in ("", "y", "yes"):
            break
        print()
        candidates = silent

    for name in candidates:
        print(f"Opening device: {name} ...\n")
        inst = None
        try:
            inst = rm.open_resource(name)         # Create instrument variable 'inst'
            if clear_first:
                inst.clear()                      # Selected Device Clear
                time.sleep(0.5)
            inst_id = inst.query("*IDN?")#.strip() # Send command to request instrument ID string

            # Query details of connected instrument to find a match. The model is
            # the second ID field, and it has to be the model itself: "4263"
            # anywhere in the string would also match another instrument's serial
            id_fields = inst_id.strip().split(",")
            if len(id_fields) >= 4 and id_fields[1] in ("4263A", "4263B"):
                is_found = True
                break  # Break out of loop (stop searching)

            print(f"Not a {target_device_id}: {inst_id.strip()}\n")

        except Exception as e:  # Not a bare 'except', so Ctrl+C still stops the script
            print(f"Instrument not connected! ({e})\n")
            if inst is not None and not clear_first and not isinstance(e, UnicodeError):
                silent.append(name)  # It opened but did not answer

        # Not our instrument: close its session before trying the next device
        if inst is not None:
            try:
                inst.close()
            except Exception:
                pass
            inst = None

    if is_found:
        break

# The search loop is complete. Did we find it?
if not is_found:
    print(f"Error: Device {target_device_id} not found")
#    inst.close()
    rm.close()
    ask("Press ENTER to exit.")
    sys.exit(1)  # Exit app with an error code

inst.timeout = 20000  # Global timeout for GPIB interface comms

inst_model = inst_id.split(",")[1]
print(f"Device {inst_model} found")
inst_serial = inst_id.split(",")[2]
print(f"Serial Number = {inst_serial}")
inst_firmware = inst_id.split(",")[3]
print(f"Firmware Revision = {inst_firmware}")
inst_version = inst.query(":SYST:VERS?")
print(f"SCPI Version = {inst_version}")

# Check for outdated firmware

if inst_model == "4263A" and float(inst_firmware) < 2.00:
    print("*** This is an outdated firmware, upgrade to 2.00 is recommended ***\n")
    
if inst_model == "4263B" and float(inst_firmware) < 1.06:
    print("*** This is an outdated firmware, upgrade to 1.06 is recommended ***\n")
    
# Check if options are already enabled and exit if so
inst_options = inst.query("*OPT?").strip()

print(f"Currently installed options: {inst_options}")

if inst_options == "001,002":
    print("Hooray! All options are already enabled!\n")
    print("Nothing more to do. Goodbye!")
    inst.write(":syst:beep")
    time.sleep(0.1)
    inst.write(":syst:beep")
    inst.close()
    rm.close()
    ask("Press ENTER to exit.")
    sys.exit(0)

elif inst_options == "001":
    print("Option 002 not enabled...")

elif inst_options == "002":
    print("Option 001 not enabled...")

else:
    print("No options are enabled...")

# The option code is computed from the serial number, exactly as the instrument
# reports it. A serial that came through garbled would give a wrong code, and the
# read-back after the write cannot tell: it only proves the words were stored.
# HP and Agilent serials are 10 capital letters and digits (JP1KE01234, 2419J00100)
if not re.fullmatch("[0-9A-Z]{10}", inst_serial):
    print(f"\nThe serial number the instrument reports, {inst_serial!r}, is not")
    print("the usual 10 capital letters and digits. The option code is computed")
    print("from it exactly as shown, so if it is wrong the code will be wrong")
    print("too, and the options will not turn on.")
    if ask("Type YES to carry on with this serial, or press ENTER to stop: ").strip() != "YES":
        print("Stopped. Nothing has been written.")
        inst.close()
        rm.close()
        ask("Press ENTER to exit.")
        sys.exit(1)

# The reset wipes the measurement setup, so say so and give a way out first
print("\nThe instrument will now be reset and self tested. The reset puts the")
print("measurement settings back to their defaults, including the cable")
print("length back to 0 m, so note down anything you need first.")
ask("Press ENTER to reset and test, or Ctrl+C to stop.")

# Send *RST reset command
print("\nResetting instrument...")
inst.write("*RST")
time.sleep(2)

# Send *TST? self test command
print("Instrument performing self test...")
try:
    inst_test = inst.query("*TST?")
except Exception as e:  # Not only VisaIOError: pyvisa-py raises socket errors and others too
    print(f"Communication error: {e}")
    print("Please check GPIB connection to instrument and try again.")
    inst.close()
    rm.close()
    ask("Press ENTER to exit.")
    sys.exit(1)

inst_error = int(inst_test)

# Don't proceed if self-test bad
if inst_error != 0:
    print("SELF TEST FAILED!")

    if inst_error & 1:  # Bit 1 set: RAM error
        print(f"Error code 1 - RAM")

    if (inst_error >> 1) & 1:  # Bit 2 set: EPROM error
        print(f"Error code 2 - EPROM")

    if (inst_error >> 2) & 1:  # Bit 3 set: Calibration error
        print(f"Error code 4 - Calibration data (EEPROM)")

    if (inst_error >> 3) & 1:  # Bit 4 set: User error
        print(f"Error code 8 - User's data (EEPROM)")

    if (inst_error >> 4) & 1:  # Bit 5 set: A/D error
        print(f"Error code 16 - A/D converter")

    if (inst_error >> 5) & 1:  # Bit 6 set: Backup error
        print(f"Error code 32 - Backup RAM")

    print("\nPlease repair instrument before proceeding.")
    inst.write(":syst:beep")
    time.sleep(0.1)
    inst.write(":syst:beep")
    time.sleep(0.1)
    inst.write(":syst:beep")
    time.sleep(0.1)
    inst.write(":syst:beep")
    inst.close()
    rm.close()
    ask("Press ENTER to exit.")
    sys.exit(1)

print("Self test OK!\n")
inst.write(":syst:beep")
ask("Ready to write option codes.\nPress ENTER to write them, or Ctrl+C to stop.")

backup_words = []  # The seven words that are in the instrument before the write

try:
    # Query existing memory locations for backup snapshot and print to screen
    print("Reading instrument memory before write for backup:")
    print("Memory start address: 1966144")
    inst.write(":TEST:MEM:ADDR 1966144")

    for x in range(7):
        backup_words.append(int(inst.query(":TEST:MEM:WORD?")))
        print("Read word: {}".format(backup_words[-1]))

except Exception as e:
    print(f"Communication error: {e}")
    print("Please check GPIB connection to instrument and try again.")
    inst.close()
    rm.close()
    ask("Press ENTER to exit.")
    sys.exit(1)

# Save those words to a text file beside the script, with the commands that put
# them back. On screen alone they are gone as soon as the window closes
backup_name = "4263_option_backup_{}_{}.txt".format(
    "".join(c if c.isalnum() else "_" for c in inst_serial), time.strftime("%Y%m%d_%H%M%S"))
backup_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), backup_name)

try:
    with open(backup_path, "w") as backup_file:
        backup_file.write("HP / Agilent 4263A/B option data backup\n")
        backup_file.write("Saved by the Option Unlocker Script on {}\n\n".format(
            time.strftime("%Y-%m-%d %H:%M:%S")))
        backup_file.write("Instrument: {}\n".format(inst_id.strip()))
        backup_file.write("Options before the write: {}\n\n".format(inst_options))
        backup_file.write("The seven words at memory address 1966144 before anything was written,\n")
        backup_file.write("as the instrument reported them:\n")
        for value in backup_words:
            backup_file.write("{}  (0x{:04X})\n".format(value, value & 0xFFFF))
        backup_file.write("\nTo put them back, send these commands to the instrument,\n")
        backup_file.write("then switch it off and on:\n")
        backup_file.write(":TEST:MEM:ADDR 1966144\n")
        for value in backup_words:
            # The instrument takes a word as -32768 to 32767, so one it reported
            # above 32767 goes back as the same 16 bits written as a negative number
            backup_file.write(":TEST:MEM:WORD {}\n".format(value - 65536 if value > 32767 else value))
    print(f"Backup saved: {backup_path}")

except OSError as e:
    backup_path = None
    print(f"\nThe backup could not be saved to a file ({e}).")
    print("Copy the seven words above somewhere safe before carrying on.")
    ask("Press ENTER to write the option codes anyway, or Ctrl+C to stop.")

# ----Start of checksum magic----
# Special thanks to user Miek on eevblog.com forums for figuring this out!
# https://www.eevblog.com/forum/testgear/i_ve-got-a-hacking-challenge-for-you-guys!/msg4393006/#msg4393006
sn = bytes(inst_serial, "ascii")
yhp = b"YHP Kobe-Instrument-Division HP4263A.   "

result = [0] * 8

for i, c in enumerate(sn):
    u1 = (c * i) % 0x28
    for j in range(len(result)):
        u2 = (u1 % 0x28)
        result[j] += yhp[u2]
        u1 += 1

result = [(x % 0x5f) + 0x20 for x in result]
# ----End of checksum magic----

# Insert fixed values
result.insert(0, 0x31)  # 1st byte Enable option 001 (ascii "1") (Preceeding two zeroes are already set, so are ignored here)
result.insert(1, 0x00)  # 2nd byte (ascii "Null")
result.append(0x30)     # Last 3 bytes (ascii "0") to enable option 002
result.append(0x30)     # Last 3 bytes (ascii "0") to enable option 002
result.append(0x32)     # Last 3 bytes (ascii "2") to enable option 002
result.append(0x00)     # Last null to round out the last word

# Assemble fixed values and checksum into correct order of unsigned integers and write to instrument
words = [
    (result[0] << 8) + result[1],  # 0x3100 - Option 001 with null terminator written from EPROM address 0x20
    (result[2] << 8) + result[3],  # checksum
    (result[4] << 8) + result[5],  # checksum
    (result[6] << 8) + result[7],  # checksum
    (result[8] << 8) + result[9],  # checksum
    (result[10] << 8) + result[11],  # 0x3030 - Option 002 Written from EPROM address 0x2A
    (result[12] << 8) + result[13],  # 0x3200 - Option 002 with null terminator
]

print("\nWriting option 001 and 002 unlock codes to instrument:")
print("Memory start address: 1966144")

try:
    lock_keys()  # Lock keypad to prevent imperial entanglements
    writing = True
    inst.write(":TEST:MEM:ADDR 1966144")

    for i, value in enumerate(words):
        inst.write(f":TEST:MEM:WORD {value}")
        print(f"Written word: {value}")

except Exception as e:
    print(f"Communication error: {e}")
    print("**Connection was lost during write to EEPROM!**")
    print("This is recoverable, please check power and")
    print("GPIB connections and run the script again.")
    unlock_keys()
    inst.close()
    rm.close()
    ask("Press ENTER to exit.")
    sys.exit(1)

# Verify written values, if ok instruct user to reboot instrument, if not inform user of failure.
print("\nReading instrument memory addresses for verification...")

try:
    # set the address to start reading from
    inst.write(":TEST:MEM:ADDR 1966144")
    read_words = []  # Initialise an empty list
    for x in range(7):
        read_words.append(int(inst.query(":TEST:MEM:WORD?")))

except Exception as e:
    print(f"Communication error: {e}")
    print("The option codes were sent but could not be read back to check them.")
    print("Please check GPIB connection to instrument and run the script again.")
    unlock_keys()
    inst.close()
    rm.close()
    ask("Press ENTER to exit.")
    sys.exit(1)

if words != read_words:
    print("Boo, Write unsuccessful.\n")

    # Show what did not take, and what the instrument has to say about it
    print("Word   Written   Read back")
    for i, value in enumerate(words):
        print("{:>4}   {:>7}   {:>9}{}".format(
            i + 1, value, read_words[i], "" if value == read_words[i] else "   <-- differs"))

    print("\nInstrument error queue (it can also hold errors from before this run):")
    try:
        for x in range(10):
            inst_err = inst.query(":SYST:ERR?").strip()
            print(f"  {inst_err}")
            if inst_err.lstrip("+").startswith("0"):
                break
    except Exception as e:
        print(f"  (could not be read: {e})")

    if read_words == backup_words:
        print("\nNone of the seven words changed: the instrument still holds the")
        print("option data it had before.")
    else:
        print("\nThe option data in the instrument is not what was written, so the")
        print("options may not work until it is written in full.")
    print("Check for faults and run the script again: it writes all seven")
    print("words every time.")
    if backup_path:
        print(f"The words that were there before are saved in:\n{backup_path}")
    inst.write(":syst:beep")
    time.sleep(0.1)
    inst.write(":syst:beep")
    time.sleep(0.1)
    inst.write(":syst:beep")
    time.sleep(0.1)
    inst.write(":syst:beep")
    unlock_keys()
    inst.close()
    rm.close()
    ask("Press ENTER to exit.")
    sys.exit(1)

writing = False  # All seven words read back as written

print("Hooray, write successful!")
print("\nPlease manually reboot instrument to activate enabled options.")
print("Then run this script once more: it should say that all options")
print("are already enabled.")
if backup_path:
    print(f"\nThe option data that was there before is saved in:\n{backup_path}")
inst.write(":syst:beep")
time.sleep(0.1)
inst.write(":syst:beep")
unlock_keys()
inst.close()
rm.close()
ask("Press ENTER to exit.")
print("\nSo long and thanks for all the fish.")
time.sleep(2)
sys.exit(0)
