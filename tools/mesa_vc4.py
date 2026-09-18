"""Shared source pin and Debian identity for the private VC4 runtime."""

UPSTREAM_VERSION = "26.2.0"
PACKAGE = "lilygo-ui-mesa-vc4"
PACKAGE_VERSION = f"{UPSTREAM_VERSION}-2"
ARCHITECTURE = "arm64"
SOURCE_URL = f"https://archive.mesa3d.org/mesa-{UPSTREAM_VERSION}.tar.xz"
SOURCE_SHA256 = "efd4bb08cdb7c365a812cd4e6c9202ab55b2f22cdcd13c7d6c4f9647b799a4ef"
PREFIX = "/usr/lib/lilygo-ui/mesa-vc4"

OPTIONS = [
    "-Dgallium-drivers=vc4", "-Dvulkan-drivers=[]", "-Dplatforms=[]",
    "-Dllvm=disabled", "-Ddraw-use-llvm=false", "-Dglx=disabled", "-Dglvnd=disabled",
    "-Dopengl=false", "-Dgles1=disabled", "-Dgles2=enabled", "-Degl=enabled", "-Dgbm=enabled",
    "-Dexpat=disabled", "-Dxmlconfig=disabled", "-Dzstd=disabled", "-Dzlib=enabled",
    "-Dshader-cache=enabled", "-Dgallium-va=disabled", "-Dgallium-rusticl=false",
    "-Dvideo-codecs=[]", "-Dbuild-tests=false", "-Dtools=[]", "-Ddisplay-info=disabled",
    "-Dlibunwind=disabled", "-Dlmsensors=disabled",
]
