cmake_minimum_required(VERSION 3.22)
# Composants Tailscale, hors de Nextcloud (tools/fetch_tailnet.py). Sans eux, le firmware se construit sans le direct.
set(tailnet_dir "$ENV{HOME}/.cache/voiture-ecu/third_party")
if(EXISTS "${tailnet_dir}/microlink/CMakeLists.txt")
    set(EXTRA_COMPONENT_DIRS "${tailnet_dir}")
endif()
include($ENV{IDF_PATH}/tools/cmake/project.cmake)
project(slcan_bridge)
