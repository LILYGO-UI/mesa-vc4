# lilygo-ui-mesa-vc4

为 LILYGO UI 提供精简的 ARM64 Mesa VC4 运行库。CM0 是首个产品配置；仓库可独立构建、检查和打包，不依赖 Launcher 或 AppKit 源码。

当前上游版本为 **Mesa 26.2.0**，Debian 包版本为 **26.2.0-2**。`-2` 是本仓库的打包修订号，不代表 Mesa 源码升级。源码下载地址、SHA-256、功能选项和包身份统一记录在 [tools/mesa_vc4.py](tools/mesa_vc4.py)。

- 保留 VC4、GBM、EGL、GLES2；关闭 LLVM、其他 GPU 驱动、Vulkan、桌面 OpenGL、X11、Wayland 和视频编解码。
- 安装到 `/usr/lib/lilygo-ui/mesa-vc4/`，与系统 Mesa 并存。
- DEB 只包含运行库、许可证和构建记录；不包含开发头文件，不修改系统动态库配置，不自动启用服务。
- 目标系统提供 VC4 DRM 内核驱动。应用使用这套 GBM/EGL/GLES2 库时，须具备对应的 GLES 渲染支持。

## 构建与安装

准备 Python 3.12+、AArch64 Linux 工具链、目标系统 sysroot、Flex、Bison 3+ 和 `dpkg-deb`，在本仓库根目录运行：

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-build.txt
.venv/bin/python tools/build-mesa-vc4.py \
  --sysroot /path/to/aarch64-sysroot \
  --work-dir /path/to/mesa-vc4-work \
  --meson "$PWD/.venv/bin/meson" \
  --ninja "$PWD/.venv/bin/ninja" \
  --bison /path/to/bison-3/bin/bison
```

输出包括 `lilygo-ui-mesa-vc4_26.2.0-2_arm64.deb`、ELF 检查报告、包文件清单、发布元数据和 SHA-256 校验文件。具体依赖、工具参数及已有构建的打包方式见[构建文档](docs/build.md)。

将 DEB 复制到目标板后安装：

```sh
sudo apt install ./lilygo-ui-mesa-vc4_26.2.0-2_arm64.deb
```

安装后由产品配置选择是否使用私有库。[systemd 配置示例](examples/systemd/50-vc4-runtime.conf)适用于 Launcher 及其启动的应用；[构建文档](docs/build.md#activation-and-target-validation)说明启用、验证和回退方法。新构建和新打包版本须完成目标板验证后再纳入正式镜像。

## LPM 工作流

使用支持 `runtime` 和 `script` 后端的新版 LPM，并为本仓库选择 Python 3.12+。
例如 `uv tool install --force --editable /path/to/lpm --python /path/to/python3.12`
可安装本地开发版本；已有应用的 CMake 工作流不变。
本仓库的 `lpm.toml` 只配置项目类型和工作流，包版本继续由
`tools/mesa_vc4.py` 维护。

```sh
lpm test
mkdir -p .lpm
cp config/vc4.example.toml .lpm/vc4.toml
# 编辑 .lpm/vc4.toml，设置 sysroot 和本机工具路径
lpm pack
lpm deploy --host 192.168.8.206 --user pi
```

`lpm test` 使用 LPM 的 Python 运行标准库测试，并将逐项结果写入
`.lpm/test-results.xml`；`lpm test --report /path/to/results.xml` 可改变位置。
测试不需要 Mesa 编译环境。`.lpm/vc4.toml` 是不提交的机器配置；所有相对路径
从仓库根目录解析。构建默认优先使用 `.venv/bin/python` 及其同目录下的 Meson、
Ninja，也可以在机器配置中指定这些工具和 Bison 3 的路径。

`lpm pack --output /path/to/packages` 可指定产物目录。已有同名产物不会覆盖；
重新打包时选择新的输出目录，正式更改包内容时递增打包修订号。
`lpm deploy` 上传已有 DEB 并通过 `dpkg` 安装，目标板须预先满足依赖。
运行库不提供模拟器，因此不支持 `lpm start/stop`；它支持 runtime 的元数据和
发布流程。先完成本地打包并核对生成的 `.release.json` 与 `.sha256`，然后可提交
到 `packages`：

```sh
lpm metadata --format publish-json
lpm publish --runtime dist/lilygo-ui-mesa-vc4_26.2.0-2_arm64.deb
```

发布命令会把 runtime 记录提交到 `runtimes/lilygo-ui-mesa-vc4/` 并创建审核用的
Pull Request；它需要已登录 GitHub 的 LPM、可访问 GitHub API 的网络和创建 Fork/PR
所需的权限。私有库的服务启用仍由产品配置负责。

## 系统镜像

pi-gen 消费固定版本的 DEB 和 `.release.json`，先核对架构、版本与 SHA-256，再安装进镜像。[pi-gen 集成文档](docs/pi-gen.md)提供离线包目录和自定义 stage 示例。

本仓库负责 Mesa 运行库；产品镜像仓库负责包版本清单、其他应用、硬件配置和服务启用。Git 远端、发布托管位置和 APT 软件源由项目维护者另行配置。

## 许可证

Mesa 各文件保留其原始版权和许可证。打包工具附带上游 `docs/license.rst`、`licenses/` 和源文件许可证声明，详见[构建文档](docs/build.md#licensing)。
