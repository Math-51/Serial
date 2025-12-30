"""
serial_port_selector.py

Simple script to list available serial ports and let the user choose one.

- Uses pyserial's list_ports to discover ports
- Provides a numbered list and accepts:
  - a number to select that port
  - a port name (e.g., COM3) to select directly
  - 'r' to refresh the list
  - 'q' to quit

Requirements:
- Install pyserial: pip install pyserial
"""

from typing import List, Optional, TextIO
import time
import csv
import serial
import serial.tools.list_ports

# ---------------- USER CONFIG ----------------
# Set the baud rate your device uses here (edit this value directly):
BAUDRATE = 115200  # e.g., 9600, 19200, 115200
# Path to the CSV log file. It will be overwritten each time the script runs.
LOG_PATH = "log.csv"

# Timestamp format: UNIX time with milliseconds (float seconds since epoch)
# Example: 1700000000.123
# To change the format, adjust how timestamps are formatted in stream_serial

# Set the baud rate your device uses here (edit this value directly):
BAUDRATE = 115200  # e.g., 9600, 19200, 115200
# ---------------------------------------------


def find_serial_ports() -> List[serial.tools.list_ports.ListPortInfo]:
    """Return a list of available serial ports (ListPortInfo objects)."""
    return list(serial.tools.list_ports.comports())


def print_ports(ports: List[serial.tools.list_ports.ListPortInfo]) -> None:
    """Print the available ports in a friendly numbered list."""
    if not ports:
        print("No serial ports found.")
        return
    print("Available serial ports:")
    for i, p in enumerate(ports, start=1):
        # p.device is the port name (e.g., COM3 or /dev/ttyUSB0)
        # p.description gives more info about the device
        print(f"  {i}) {p.device} - {p.description}")


def choose_port(ports: List[serial.tools.list_ports.ListPortInfo]) -> Optional[str]:
    """
    Let the user choose a port.
    Returns the chosen port device string (e.g., 'COM3') or None on quit.
    """
    if not ports:
        return None

    while True:
        choice = input(
            "Enter port number, port name (e.g., COM3), 'r' to refresh, or 'q' to quit: "
        ).strip()

        if choice.lower() == "q":
            print("Quitting without selecting a port.")
            return None

        if choice.lower() == "r":
            # Refresh list in calling code by returning a sentinel
            return "REFRESH"

        # Accept numeric selection
        if choice.isdigit():
            idx = int(choice) - 1
            if 0 <= idx < len(ports):
                selected = ports[idx].device
                print(f"Selected: {selected}")
                return selected
            else:
                print("Invalid number, please try again.")
                continue

        # Accept typed port name (exact match or case-insensitive)
        for p in ports:
            if choice.lower() == p.device.lower():
                print(f"Selected: {p.device}")
                return p.device

        print("Could not interpret input. Try again.")


def stream_serial(port: str, baudrate: int, log_path: str = "log.csv", timeout: float = 1.0) -> None:
    """Open the serial port, print incoming CSV lines with timestamp, and write to a log CSV.

    The log file at `log_path` will be overwritten when the script starts. The
    first non-empty line received is treated as the CSV header and will be
    augmented by adding a first column named 'time' (or 'time_pc' if the header
    already contains a leading 'time' field). Each subsequent data row will be
    written with the current PC-local UNIX timestamp prepended (seconds.milliseconds).
    Use Ctrl-C to stop streaming and return to the port selection menu.
    """
    header_seen = False
    header_line: str | None = None
    header_prefix = "time"

    try:
        # Open (and overwrite) the CSV log file up front so it's truncated each run
        with open(log_path, "w", newline="", encoding="utf-8") as csvfile:
            writer = csv.writer(csvfile)

            try:
                with serial.Serial(port, baudrate, timeout=timeout) as ser:
                    print(f"Opened {port} at {baudrate} baud. Streaming to '{log_path}'. Press Ctrl-C to stop streaming.")
                    while True:
                        try:
                            raw = ser.readline()
                            if not raw:
                                # No data received within timeout; continue waiting
                                continue

                            # Decode and strip newline characters
                            line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
                            if not line:
                                # blank line, skip
                                continue

                            # If we haven't seen a header yet, treat this first non-empty line as header
                            if not header_seen:
                                header_line = line
                                fields = [f.strip() for f in header_line.split(",")]
                                if fields and fields[0].lower() == "time":
                                    # Device already provides a 'time' column as first field;
                                    # to keep PC timestamp without clobbering device column,
                                    # use a different name.
                                    header_prefix = "time_pc"
                                    print("Note: header already contains 'time'; adding PC timestamp as 'time_pc'.")
                                else:
                                    header_prefix = "time"

                                new_header_fields = [header_prefix] + fields
                                print(",".join(new_header_fields))
                                writer.writerow(new_header_fields)
                                csvfile.flush()
                                header_seen = True
                                continue

                            # If device re-sends the header later, print augmented header again (do not rewrite file header)
                            if line == header_line:
                                print(f"{header_prefix},{line}")
                                continue

                            # Otherwise it's a data row; prepend timestamp (UNIX seconds with ms)
                            data_fields = [f.strip() for f in line.split(",")]
                            ts = time.time()
                            out_fields = [f"{ts:.3f}"] + data_fields
                            print(",".join(out_fields))
                            writer.writerow(out_fields)
                            csvfile.flush()

                        except KeyboardInterrupt:
                            # Allow user to stop streaming with Ctrl-C; return to main menu
                            print("\nStreaming interrupted by user.")
                            return

                        except serial.SerialException as e:
                            print(f"Serial error while reading: {e}")
                            break

            except Exception as e:
                print(f"Failed to open {port} at {baudrate} baud: {e}")

    except Exception as e:
        print(f"Failed to open or write to log file '{log_path}': {e}")


def main() -> None:
    """Main loop: list ports, allow selection, handle refresh/quit, then stream."""
    while True:
        ports = find_serial_ports()
        print_ports(ports)

        if not ports:
            # If none found, allow the user to retry or quit
            ans = input("No ports found. Press Enter to retry, or 'q' to quit: ").strip()
            if ans.lower() == "q":
                print("No port selected; exiting.")
                return
            else:
                continue

        selected = choose_port(ports)
        if selected is None:
            return
        if selected == "REFRESH":
            # user chose to refresh the list
            continue

        # At this point we have a selected port name
        print(f"Port to use: {selected}")
        # Stream data from the selected port using BAUDRATE defined at the top
        try:
            stream_serial(selected, BAUDRATE, LOG_PATH)
        except KeyboardInterrupt:
            # Allow user to stop streaming with Ctrl-C; return to port selection
            print("\nStreaming interrupted by user.")
            continue
        except Exception as e:
            print(f"Error during streaming: {e}")
            continue


if __name__ == "__main__":
    main()
