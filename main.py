import time
import sys
from pythonnet import load
import serial
load("netfx")
import clr


LHM_DLL_PATH = r"C:\Users\oreo\.nuget\packages\librehardwaremonitorlib\0.9.4\lib\net472\LibreHardwareMonitorLib.dll"
SERIAL_PORT = "COM6"
BAUD_RATE = 115200
UPDATE_INTERVAL_S = 2.0

clr.AddReference(LHM_DLL_PATH)

from LibreHardwareMonitor.Hardware import Computer, HardwareType, SensorType


def make_computer():
    computer = Computer()
    computer.IsCpuEnabled = True
    computer.IsGpuEnabled = True
    computer.IsMemoryEnabled = True
    computer.Open()
    return computer


# def debug_dump_cpu_sensors(computer):
#     for hw in computer.Hardware:
#         hw.Update()
#         if hw.HardwareType == HardwareType.Cpu:
          
#             for sensor in hw.Sensors:
#                 print(f"  [{sensor.SensorType}] {sensor.Name} = {sensor.Value}")

#             # some CPUs expose per-core-group data as SubHardware rather
#             # than flat under hw.Sensors - dump that too if present
#             for sub in hw.SubHardware:
#                 sub.Update()
               
#                 for sensor in sub.Sensors:
#                     print(f"    [{sensor.SensorType}] {sensor.Name} = {sensor.Value}")
  


def read_stats(computer):
    """Walk all hardware/sensors and pull out the values we care about."""
    cpu_temp = cpu_load = gpu_temp = gpu_load = ram_used = ram_total = 0.0

    for hw in computer.Hardware:
        hw.Update()

        if hw.HardwareType == HardwareType.Cpu:
            for sensor in hw.Sensors:
                if sensor.SensorType == SensorType.Temperature and sensor.Value is not None:
                    # Prefer a "Package"/"Tctl"/"Tdie"-style aggregate sensor if present
                    if cpu_temp == 0.0 or "Package" in sensor.Name or "Tctl" in sensor.Name or "Tdie" in sensor.Name:
                        cpu_temp = float(sensor.Value)
                elif sensor.SensorType == SensorType.Load and sensor.Value is not None:
                    if "Total" in sensor.Name:
                        cpu_load = float(sensor.Value)

        elif hw.HardwareType in (HardwareType.GpuNvidia, HardwareType.GpuAmd, HardwareType.GpuIntel):
            for sensor in hw.Sensors:
                if sensor.SensorType == SensorType.Temperature and sensor.Value is not None:
                    if gpu_temp == 0.0 or "Core" in sensor.Name or "Hot Spot" in sensor.Name:
                        gpu_temp = float(sensor.Value)
                elif sensor.SensorType == SensorType.Load and sensor.Value is not None:
                    if "Core" in sensor.Name or gpu_load == 0.0:
                        gpu_load = float(sensor.Value)

        elif hw.HardwareType == HardwareType.Memory:
            mem_used = mem_available = None
            for sensor in hw.Sensors:
                if sensor.SensorType == SensorType.Data:
                    # Match exact names to avoid "Virtual Memory Used/Available"
                    # (physical + page file) clobbering the physical RAM values.
                    if sensor.Name == "Memory Used" and sensor.Value is not None:
                        mem_used = float(sensor.Value)
                    elif sensor.Name == "Memory Available" and sensor.Value is not None:
                        mem_available = float(sensor.Value)
            if mem_used is not None:
                ram_used = mem_used
            if mem_used is not None and mem_available is not None:
                ram_total = mem_used + mem_available

    return cpu_temp, cpu_load, gpu_temp, gpu_load, ram_used, ram_total


def main():
    try:
        computer = make_computer()
    except Exception as e:
        
        sys.exit(1)

    # debug_dump_cpu_sensors(computer)

    try:
        ser = serial.Serial(SERIAL_PORT, BAUD_RATE, timeout=1)
        time.sleep(2)
    except Exception as e:

        sys.exit(1)

    try:
        while True:
            cpu_temp, cpu_load, gpu_temp, gpu_load, ram_used, ram_total = read_stats(computer)
            line = (
                f"CPU:{cpu_temp:.1f},{int(round(cpu_load))}|"
                f"GPU:{gpu_temp:.1f},{int(round(gpu_load))}|"
                f"RAM:{ram_used:.1f},{ram_total:.1f}\n"
            )
            ser.write(line.encode("ascii"))
            time.sleep(UPDATE_INTERVAL_S)
    except KeyboardInterrupt:
        print("\nStopping. The ESP32 will fall back to its idle GIF after ~3s of silence.")
    finally:
        ser.close()
        computer.Close()


if __name__ == "__main__":
    main()