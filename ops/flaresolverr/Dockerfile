# FlareSolverr plus Mesa, so its Chromium draws WebGL on the Intel or AMD GPU that compose.gpu.yml
# passes in.  With the stock image's software renderer (SwiftShader), challenges on some sites
# time out since December 2026: https://github.com/FlareSolverr/FlareSolverr/issues/1835
FROM ghcr.io/flaresolverr/flaresolverr:latest
USER root
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        mesa-vulkan-drivers libvulkan1 libgl1 libegl1 libgles2 libxext6 libx11-xcb1 \
    && rm -rf /var/lib/apt/lists/* \
    && echo 'export CHROMIUM_FLAGS="$CHROMIUM_FLAGS --use-gl=angle --use-angle=vulkan --enable-features=Vulkan --ignore-gpu-blocklist"' \
        > /etc/chromium.d/gpu
USER flaresolverr
