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
import threading
import collections
import sys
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


# Plotting configuration
PLOT_BUFFER = 2000  # maximum number of points stored per series
PLOT_UPDATE_INTERVAL = 0.1  # seconds between plot refreshes


def serial_reader(port: str, baudrate: int, log_path: str, header_event: threading.Event, stop_event: threading.Event, header_container: list, buffers_container: list, timeout: float = 1.0) -> None:
    """Read from serial port, write to CSV log, and append rows to buffers.

    This function runs in a background thread. It writes a CSV file (overwritten
    at start) and appends incoming numeric values into deques stored in
    `buffers_container` for plotting. When the header is discovered it is saved
    into `header_container[0]` and `header_event` is set.
    """
    header_seen = False
    header_line: str | None = None
    header_prefix = "time"

    try:
        with open(log_path, "w", newline="", encoding="utf-8") as csvfile:
            writer = csv.writer(csvfile)

            try:
                with serial.Serial(port, baudrate, timeout=timeout) as ser:
                    print(f"Opened {port} at {baudrate} baud. Streaming to '{log_path}'. Press Ctrl-C to stop streaming.")
                    while not stop_event.is_set():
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
                                    header_prefix = "time_pc"
                                    print("Note: header already contains 'time'; adding PC timestamp as 'time_pc'.")
                                else:
                                    header_prefix = "time"

                                new_header_fields = [header_prefix] + fields
                                print(",".join(new_header_fields))
                                writer.writerow(new_header_fields)
                                csvfile.flush()

                                # Initialize buffers: one deque per column (time + data fields)
                                buffers = [collections.deque(maxlen=PLOT_BUFFER) for _ in new_header_fields]
                                buffers_container.append(buffers)

                                # Store header and notify plotter
                                header_container.append(new_header_fields)
                                header_event.set()

                                header_seen = True
                                continue

                            # If device re-sends the header later, print augmented header again
                            if line == header_line:
                                print(f"{header_prefix},{line}")
                                continue

                            # Otherwise it's a data row; prepend timestamp (UNIX seconds with ms)
                            data_fields = [f.strip() for f in line.split(",")]
                            ts = time.time()
                            out_fields = [f"{ts:.3f}"] + data_fields

                            # Print and write to CSV
                            print(",".join(out_fields))
                            writer.writerow(out_fields)
                            csvfile.flush()

                            # Push numeric values into buffers for plotting
                            buffers = buffers_container[0]
                            # First column is timestamp (float)
                            try:
                                buffers[0].append(float(f"{ts:.3f}"))
                            except Exception:
                                buffers[0].append(float("nan"))

                            # Remaining columns: try to convert to float, else NaN
                            for i, val in enumerate(data_fields, start=1):
                                try:
                                    num = float(val)
                                except Exception:
                                    num = float("nan")
                                buffers[i].append(num)

                        except serial.SerialException as e:
                            print(f"Serial error while reading: {e}")
                            break

            except Exception as e:
                print(f"Failed to open {port} at {baudrate} baud: {e}")

    except Exception as e:
        print(f"Failed to open or write to log file '{log_path}': {e}")


def run_plotter(header_fields: list, buffers: list, stop_event: threading.Event) -> None:
    """Create a live-updating plot for the data in `buffers`.

    `header_fields` is a list of column names where index 0 is 'time' and the
    following are data series names. `buffers` is a list of deques with the same
    length as `header_fields`. The function runs in the main thread and returns
    when `stop_event` is set (e.g., when the user hits Ctrl-C).
    """
    # Try to import matplotlib when actually needed; provide user-friendly error
    try:
        import matplotlib.pyplot as plt
        import matplotlib.dates as mdates
        from matplotlib.ticker import FuncFormatter
        from datetime import datetime
    except Exception as e:
        print(f"Matplotlib is required for plotting but could not be imported: {e}")
        return

    plt.ion()
    fig, ax = plt.subplots()

    series_names = header_fields[1:]
    num_series = len(series_names)

    # Prepare line objects for each series
    lines = []
    for name in series_names:
        line_obj, = ax.plot([], [], label=name)
        lines.append(line_obj)

    ax.set_xlabel(header_fields[0])
    ax.set_ylabel("value")

    # Create legend and make entries clickable to show/hide corresponding curves
    legend = ax.legend()
    legend_lines = legend.get_lines() if legend else []

    # Make legend items pickable and initialize alpha
    for legline in legend_lines:
        legline.set_picker(5)  # 5 points tolerance
        legline.set_alpha(1.0)

    def _on_pick(event):
        # Toggle visibility of the corresponding original line
        legline = event.artist
        try:
            idx = legend_lines.index(legline)
        except ValueError:
            return
        origline = lines[idx]
        vis = not origline.get_visible()
        origline.set_visible(vis)
        # Indicate hidden state in legend by lowering alpha
        legline.set_alpha(1.0 if vis else 0.2)
        # Recompute axis limits using only visible artists, then redraw
        try:
            ax.relim(visible_only=True)
            ax.autoscale_view()
        except Exception:
            pass
        fig.canvas.draw_idle()

    fig.canvas.mpl_connect('pick_event', _on_pick)

    # Format x-axis to show human-readable time derived from UNIX seconds
    def _time_formatter(x, pos=None):
        # Convert matplotlib date number to datetime and format to HH:MM:SS.mmm
        dt = mdates.num2date(x)
        return dt.strftime('%H:%M:%S.%f')[:-3]

    ax.xaxis.set_major_formatter(FuncFormatter(_time_formatter))
    ax.xaxis.set_major_locator(mdates.AutoDateLocator())
    fig.autofmt_xdate()
    fig.tight_layout()

    try:
        while not stop_event.is_set():
            xs = list(buffers[0])
            if xs:
                # Update each series
                for i in range(num_series):
                    ys = list(buffers[i + 1])
                    # Truncate or pad ys to match xs length
                    if len(ys) != len(xs):
                        # If lengths mismatch, align to most recent values
                        minlen = min(len(xs), len(ys))
                        xs_plot = xs[-minlen:]
                        ys_plot = ys[-minlen:]
                    else:
                        xs_plot = xs
                        ys_plot = ys

                    # Convert UNIX epoch seconds into matplotlib date numbers for plotting
                    try:
                        xnum = mdates.epoch2num(xs_plot)
                    except Exception:
                        # Fallback: convert using datetime
                        xnum = [mdates.date2num(datetime.fromtimestamp(x)) for x in xs_plot]

                    lines[i].set_data(xnum, ys_plot)

                # Autoscale only using visible lines
                ax.relim(visible_only=True)
                ax.autoscale_view()
                plt.draw()
            plt.pause(PLOT_UPDATE_INTERVAL)
    except KeyboardInterrupt:
        # User stopped plotting
        stop_event.set()
    finally:
        plt.ioff()
        plt.close(fig)


def stream_and_plot(port: str, baudrate: int, log_path: str = "log.csv") -> None:
    """High-level function to stream serial data, log to CSV, and plot live."""
    header_event = threading.Event()
    stop_event = threading.Event()
    header_container: list = []  # will hold the header list at index 0
    buffers_container: list = []  # will hold one element: list of buffers

    reader = threading.Thread(target=serial_reader, args=(port, baudrate, log_path, header_event, stop_event, header_container, buffers_container), daemon=True)
    reader.start()

    # Wait for header or until user interrupts
    try:
        if not header_event.wait(timeout=10.0):
            print("No header detected within 10s. Waiting for data; plotting will start when header arrives.")
            # Wait indefinitely until header or stop
            while not header_event.is_set() and reader.is_alive():
                time.sleep(0.1)

        if not header_container:
            print("No header received; nothing to plot. Returning to port selection.")
            stop_event.set()
            reader.join(timeout=1.0)
            return

        header_fields = header_container[0]
        buffers = buffers_container[0]

        # Run plotter in main thread (blocking until stop_event set)
        run_plotter(header_fields, buffers, stop_event)

    except KeyboardInterrupt:
        print("\nPlotting interrupted by user.")
        stop_event.set()
    finally:
        stop_event.set()
        reader.join(timeout=1.0)


def gui_select_port(initial_ports: list) -> tuple[str | None, int | None, str | None]:
    """Display a simple Tkinter GUI to pick a serial port, baudrate and log filename.

    Returns (port_device, baud, log_path) on connect, or (None, None, None) if the user quits.
    Falls back to terminal selection if Tkinter cannot be imported or if the GUI
    is closed with the Quit button.
    """
    try:
        import tkinter as tk
        from tkinter import ttk, messagebox
    except Exception as e:
        print(f"Tkinter not available ({e}); falling back to terminal selection.")
        return None, None, None

    # Build mapping of display->device
    def build_display_list():
        ports = find_serial_ports()
        display = [f"{p.device} - {p.description}" for p in ports]
        mapping = {display[i]: ports[i].device for i in range(len(ports))}
        return display, mapping

    root = tk.Tk()
    root.title("Serial Port Connect")

    tk.Label(root, text="Select serial port:").grid(row=0, column=0, padx=8, pady=4, sticky="w")
    port_var = tk.StringVar()
    port_combo = ttk.Combobox(root, textvariable=port_var, width=40, state="readonly")
    port_combo.grid(row=0, column=1, padx=8, pady=4)

    tk.Label(root, text="Baud rate:").grid(row=1, column=0, padx=8, pady=4, sticky="w")
    baud_var = tk.StringVar()
    baud_choices = ["4800", "9600", "19200", "28800", "38400", "57600", "115200"]
    baud_combo = ttk.Combobox(root, textvariable=baud_var, values=baud_choices, state="readonly")
    baud_combo.grid(row=1, column=1, padx=8, pady=4)
    baud_combo.set(str(BAUDRATE))

    tk.Label(root, text="Log filename:").grid(row=2, column=0, padx=8, pady=4, sticky="w")
    log_var = tk.StringVar()
    log_entry = tk.Entry(root, textvariable=log_var, width=40)
    log_entry.grid(row=2, column=1, padx=8, pady=4)
    log_var.set(str(LOG_PATH))

    # Buttons
    button_frame = tk.Frame(root)
    button_frame.grid(row=3, column=0, columnspan=2, pady=8)

    result = {"port": None, "baud": None, "log": None}

    display_list, mapping = build_display_list()
    port_combo['values'] = display_list
    if display_list:
        port_combo.current(0)

    def refresh():
        nonlocal display_list, mapping
        display_list, mapping = build_display_list()
        port_combo['values'] = display_list
        if display_list:
            port_combo.current(0)
        print("Refreshed port list")

    def connect():
        sel = port_var.get()
        if not sel:
            messagebox.showerror("No port", "Please select a serial port.")
            return
        device = mapping.get(sel)
        if not device:
            messagebox.showerror("Invalid selection", "Selected port not available.")
            return
        try:
            baud = int(baud_var.get())
        except Exception:
            messagebox.showerror("Invalid baud", "Please select a valid baud rate.")
            return
        logname = log_var.get().strip()
        if not logname:
            messagebox.showerror("Invalid log file", "Please enter a log filename.")
            return
        result['port'] = device
        result['baud'] = baud
        result['log'] = logname
        print(f"GUI: selected {device} at {baud} baud, logging to '{logname}'")
        root.quit()

    def do_quit():
        result['port'] = None
        result['baud'] = None
        result['log'] = None
        root.quit()

    refresh_btn = tk.Button(button_frame, text="Refresh", command=refresh)
    refresh_btn.pack(side="left", padx=6)
    connect_btn = tk.Button(button_frame, text="Connect", command=connect)
    connect_btn.pack(side="left", padx=6)
    quit_btn = tk.Button(button_frame, text="Quit", command=do_quit)
    quit_btn.pack(side="left", padx=6)

    # Bind enter on baud combo to connect
    root.bind('<Return>', lambda e: connect())

    root.mainloop()
    root.destroy()

    return result['port'], result['baud'], result['log']


def terminal_fallback_select() -> tuple[str | None, int | None, str | None]:
    """Fallback selection using terminal prompts (if GUI not available)."""
    while True:
        ports = find_serial_ports()
        print_ports(ports)
        if not ports:
            ans = input("No ports found. Press Enter to retry, or 'q' to quit: ").strip()
            if ans.lower() == 'q':
                return None, None, None
            continue
        selected = choose_port(ports)
        if selected is None:
            return None, None, None
        # Ask for baud rate
        while True:
            b = input(f"Enter baud rate (4800,9600,19200,28800,38400,57600,115200) [{BAUDRATE}]: ").strip()
            if not b:
                baud = BAUDRATE
                break
            try:
                baud = int(b)
                break
            except ValueError:
                print("Invalid baud, try again.")
        # Ask for log filename
        lf = input(f"Enter log filename [{LOG_PATH}]: ").strip()
        if not lf:
            lf = LOG_PATH
        return selected, baud, lf


def main() -> None:
    """Main entry: use GUI to select port and baud, fallback to terminal if needed."""
    while True:
        ports = find_serial_ports()
        # Try GUI selection
        port, baud, logname = gui_select_port(ports)
        if port is None:
            # GUI not available or user quit; try terminal fallback
            port, baud, logname = terminal_fallback_select()
            if port is None:
                print("No port selected; exiting.")
                return

        print(f"Port to use: {port} at {baud} baud, logging to '{logname}'")

        try:
            stream_and_plot(port, baud, logname)
        except KeyboardInterrupt:
            print("\nInterrupted by user; returning to selection.")
            continue
        except Exception as e:
            print(f"Error during streaming/plotting: {e}")
            continue


if __name__ == "__main__":
    main()
