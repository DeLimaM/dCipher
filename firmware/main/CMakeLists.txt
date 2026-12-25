idf_component_register(SRCS "main.c" "board_can.c" "board.c" "auto_mode.c" "auto_config.c" "auto_net.c" "archive.c" "poll_plan.c" "nas_config.c" "usb_service.c" "board_tunnel.c" "sleep_mode.c" "machine.c" "reset_info.c" "ota.c" "medianav_key.c" "cpu_load.c" "board_settings.c" "board_sys.c" "board_cpu.c" "board_storage.c" "board_net.c" "board_ota.c" "board_usb.c" "wake_log.c"
                       REQUIRES slcan tripcore stopstart buslink key esp_driver_twai esp_driver_gpio esp_driver_i2c esp_driver_usb_serial_jtag esp_hal_usb esp_driver_uart esp_adc esp_driver_sdmmc sdmmc
                                esp_wifi esp_netif esp_event nvs_flash esp_http_client esp_partition esp_timer mbedtls app_update esp_app_format microlink)
# Cause of a panic kept across the restart (board_sys.c).
target_link_options(${COMPONENT_LIB} INTERFACE "-Wl,--wrap=esp_panic_handler")
