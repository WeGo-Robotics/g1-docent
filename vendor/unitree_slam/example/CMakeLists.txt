project(slam_example)
cmake_minimum_required(VERSION 3.16)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_EXTENSIONS OFF)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

find_package(Threads REQUIRED)
find_package(unitree_sdk2 QUIET)

add_executable(keyDemo src/keyDemo.cpp)
target_include_directories(keyDemo PRIVATE include)

if(unitree_sdk2_FOUND)
    target_link_libraries(keyDemo PRIVATE unitree_sdk2 Threads::Threads)
else()
    message(STATUS "unitree_sdk2 CMake config not found; using installed libraries")

    find_path(UNITREE_INCLUDE_DIR
        NAMES unitree/robot/client/client.hpp
        PATHS /usr/local/include
        REQUIRED
    )
    find_path(DDSCXX_INCLUDE_DIR
        NAMES dds/topic/TopicTraits.hpp
        PATHS /usr/local/include/ddscxx
        REQUIRED
    )
    find_library(UNITREE_SDK2_LIBRARY
        NAMES unitree_sdk2
        PATHS /usr/local/lib
        REQUIRED
    )
    find_library(DDSCXX_LIBRARY
        NAMES ddscxx
        PATHS /usr/local/lib
        REQUIRED
    )
    find_library(DDSC_LIBRARY
        NAMES ddsc
        PATHS /usr/local/lib
        REQUIRED
    )

    target_include_directories(keyDemo PRIVATE
        "${UNITREE_INCLUDE_DIR}"
        "${DDSCXX_INCLUDE_DIR}"
    )
    target_link_libraries(keyDemo PRIVATE
        "${UNITREE_SDK2_LIBRARY}"
        "${DDSCXX_LIBRARY}"
        "${DDSC_LIBRARY}"
        Threads::Threads
        rt
    )
endif()
