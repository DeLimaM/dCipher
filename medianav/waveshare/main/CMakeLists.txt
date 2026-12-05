# Its MAC and the shared secret: written by key.sh, outside the repository.
set(link_config "${CMAKE_BINARY_DIR}/generated/link_config.h")
if(NOT EXISTS "${link_config}")
    message(FATAL_ERROR "${link_config} missing: build with key.sh")
endif()

idf_component_register(SRCS "main.c" "link.c"
                       INCLUDE_DIRS "." "${CMAKE_BINARY_DIR}/generated"
                       PRIV_REQUIRES key buslink esp_timer log nvs_flash esp_wifi esp_event esp_netif)
