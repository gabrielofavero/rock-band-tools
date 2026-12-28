cmake_minimum_required(VERSION 3.20)
project(ConMetadataExplorer LANGUAGES CXX)

find_package(Python3 REQUIRED COMPONENTS Interpreter)
set(schema "${CMAKE_CURRENT_BINARY_DIR}/RockBandCON.propdesc")
add_custom_command(
    OUTPUT "${schema}"
    COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/../_con_metadata.py" "${schema}"
    DEPENDS "${CMAKE_CURRENT_SOURCE_DIR}/../_con_metadata.py"
    VERBATIM
)
add_custom_target(ConMetadataSchema DEPENDS "${schema}")

add_library(ConMetadataExplorer SHARED handler.cpp handler.def)
target_compile_features(ConMetadataExplorer PRIVATE cxx_std_17)
target_compile_definitions(ConMetadataExplorer PRIVATE UNICODE _UNICODE NOMINMAX)
target_link_libraries(ConMetadataExplorer PRIVATE propsys ole32 uuid)
add_dependencies(ConMetadataExplorer ConMetadataSchema)
