# Tailscale (uploads over the phone hotspot): present only if tools/fetch_tailnet.py has been run.
# Tests the file, not a project variable: ESP-IDF reads this file once in a separate `cmake -P` to learn the
# REQUIRES, without the cache or the variables of the main CMakeLists.
set(tailnet_requires "")
set(tailnet_present FALSE)
if(EXISTS "$ENV{HOME}/.cache/voiture-ecu/third_party/microlink/CMakeLists.txt")
    set(tailnet_requires microlink)
    set(tailnet_present TRUE)
endif()
idf_component_register(SRCS "main.c" "can_node.c" "board.c" "auto_mode.c" "auto_config.c" "auto_net.c" "archive.c" "poll_plan.c" "nas_config.c" "board_service.c" "tailnet.c" "sleep_mode.c" "status_led.c" "reset_info.c" "ota.c" "medianav_link.c" "cpu_load.c"
                       REQUIRES slcan tripcore buslink esp_driver_twai esp_driver_gpio esp_driver_i2c esp_driver_usb_serial_jtag esp_hal_usb esp_driver_uart esp_adc esp_driver_sdmmc sdmmc
                                esp_wifi esp_netif esp_event nvs_flash esp_http_client esp_partition esp_timer mbedtls app_update esp_app_format ${tailnet_requires})
if(tailnet_present)
    target_compile_definitions(${COMPONENT_LIB} PRIVATE DCIPHER_TAILNET=1)
endif()
# Cause of a panic kept across the restart (reset_info.c).
target_link_options(${COMPONENT_LIB} INTERFACE "-Wl,--wrap=esp_panic_handler")
