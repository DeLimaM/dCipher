cmake_minimum_required(VERSION 3.22)
# TinyUSB outside Nextcloud, pinned version (see README.md): the component manager stays disabled. esp_tinyusb is
# not used: its mass storage module defines the callbacks this key provides.
set(components_dir "$ENV{HOME}/.cache/voiture-ecu/components")
if(NOT EXISTS "${components_dir}/tinyusb/CMakeLists.txt")
    message(FATAL_ERROR "tinyusb missing from ${components_dir}: see README.md")
endif()
set(EXTRA_COMPONENT_DIRS "${components_dir}/tinyusb")
include($ENV{IDF_PATH}/tools/cmake/project.cmake)
idf_build_set_property(MINIMAL_BUILD ON)
project(medianav_key)
