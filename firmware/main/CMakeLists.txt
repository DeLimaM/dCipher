idf_component_register(SRCS "main.c" "auto_mode.c" "ring_flash.c" "board_service.c"
                       REQUIRES slcan tripcore esp_driver_twai esp_driver_gpio esp_driver_usb_serial_jtag esp_hal_usb
                                esp_wifi esp_netif esp_event nvs_flash esp_http_client esp_partition esp_timer mbedtls)
