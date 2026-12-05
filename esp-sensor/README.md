# ParkSmart fake sensor (ESP32-S3, ESP-IDF, C++)

    idf.py set-target esp32s3
    idf.py menuconfig        # "ParkSmart fake sensor": Wi-Fi SSID/password, capacity, start occupancy
    idf.py build flash monitor

The monitor prints `got IP x.x.x.x -> http://x.x.x.x/status`. Test with:

    curl http://x.x.x.x/status

Point the Pi at it:

    export PARKSMART_LOT1_HOST=x.x.x.x
    python3 app.py
