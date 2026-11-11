idf_component_register(SRCS "sonde_ncm.c" "trames.c"
                       PRIV_REQUIRES esp_tinyusb esp_netif esp_event esp_http_server esp_timer esp_driver_gpio
                                     nvs_flash lwip)
