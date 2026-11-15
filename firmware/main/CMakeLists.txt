# Tailscale (envoi par le partage de connexion) : présent seulement si tools/fetch_tailnet.py a été lancé.
# Test du fichier, pas d'une variable du projet : ESP-IDF lit ce fichier une première fois dans un `cmake -P` à part
# pour connaître les REQUIRES, sans le cache ni les variables du CMakeLists principal.
set(tailnet_requires "")
set(tailnet_present FALSE)
if(EXISTS "$ENV{HOME}/.cache/voiture-ecu/third_party/microlink/CMakeLists.txt")
    set(tailnet_requires microlink)
    set(tailnet_present TRUE)
endif()
idf_component_register(SRCS "main.c" "board.c" "auto_mode.c" "archive.c" "poll_plan.c" "board_service.c" "tailnet.c" "sleep_mode.c" "status_led.c" "reset_info.c"
                       REQUIRES slcan tripcore esp_driver_twai esp_driver_gpio esp_driver_i2c esp_driver_usb_serial_jtag esp_hal_usb esp_driver_uart esp_adc esp_driver_sdmmc sdmmc
                                esp_wifi esp_netif esp_event nvs_flash esp_http_client esp_partition esp_timer mbedtls ${tailnet_requires})
if(tailnet_present)
    target_compile_definitions(${COMPONENT_LIB} PRIVATE DCIPHER_TAILNET=1)
endif()
# Cause d'une panique gardée à travers le redémarrage (reset_info.c).
target_link_options(${COMPONENT_LIB} INTERFACE "-Wl,--wrap=esp_panic_handler")
