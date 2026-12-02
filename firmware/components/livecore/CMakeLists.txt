idf_component_register(SRCS "livecore.c"
                       INCLUDE_DIRS "include")
# value * factor + offset rounded twice, as Python does: never fused into one multiply-add
target_compile_options(${COMPONENT_LIB} PRIVATE -ffp-contract=off)
