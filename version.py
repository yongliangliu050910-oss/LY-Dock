"""Version and upgrade metadata for LY-Dock."""

APP_NAME = "LY-Dock"
APP_DISPLAY_NAME = "LY-Dock 液态玻璃程序坞"
APP_VERSION = "1.1.0"
APP_BUILD_DATE = "2026-12-29"
CONFIG_SCHEMA_VERSION = 2

# Kernel mutex & IPC endpoint identifiers
SINGLE_INSTANCE_MUTEX = "Local\\LY_Dock_SingleInstance_Mutex_v1"
IPC_SERVER_NAME = "LY_Dock_IPC_Server_v1"
AUTORUN_REGISTRY_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
AUTORUN_VALUE_NAME = "LY-Dock"
AUTORUN_TASK_NAME = "LY-Dock_AutoStart"
APP_STATE_REGISTRY_KEY = r"Software\LY-Dock"
