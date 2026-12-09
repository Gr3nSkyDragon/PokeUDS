package org.pokeuds.app;

/** Which USB devices are a radio board (pokeuds/radio/esp32.py lists the same ids). Adapted from pokeldn's Setup. */
public final class Setup {
    /** Espressif's native USB Serial/JTAG (S3, C3, C6), the S2 firmware's TinyUSB CDC, and the S2 ROM's download mode. */
    public static final int ESPRESSIF_VID = 0x303a, ESPRESSIF_PID = 0x1001, ESPRESSIF_S2_PID = 0x4001, ESPRESSIF_S2_ROM_PID = 0x0002;
    /** Silicon Labs CP210x, the bridge on most classic ESP32 boards (UsbStream drives it). */
    public static final int CP210X_VID = 0x10c4, CP210X_PID = 0xea60;
    /** USB-to-UART chips on classic ESP32 boards: CP210x, CH34x, FTDI; the app drives only the CP210x. */
    private static final int[] BRIDGE_VIDS = {0x10c4, 0x1a86, 0x0403};

    public static boolean isCp210x(int vid, int pid) { return vid == CP210X_VID && pid == CP210X_PID; }

    public static boolean isBoard(int vid, int pid) {
        return vid == ESPRESSIF_VID && (pid == ESPRESSIF_PID || pid == ESPRESSIF_S2_PID || pid == ESPRESSIF_S2_ROM_PID)
            || isCp210x(vid, pid);
    }

    public static boolean isBridge(int vid) {
        for (int bridge : BRIDGE_VIDS) if (bridge == vid) return true;
        return false;
    }

    private Setup() {}
}
