# lilygo-ui-mesa-vc4

为 LILYGO UI 提供精简的 ARM64 Mesa VC4 运行库。CM0 是首个产品配置；仓库可独立构建、检查和打包，不依赖 Launcher 或 AppKit 源码。

Debian 包名和版本由 [lpm.toml](lpm.toml) 的 `project.package` 和 `project.version` 定义。上游 **Mesa 26.2.0** 的源码版本、下载地址、SHA-256 和构建选项仍在 [tools/mesa_vc4.py](tools/mesa_vc4.py) 中维护，修改包版本不会更改库文件名。

注意：新包系列从 `0.1.0` 开始，低于旧包 `26.2.0-2`。APT 不会将其视为升级；正式发布前需单独规划已有设备和软件源的迁移。以下示例按新系列编写。

- 保留 VC4、GBM、EGL、GLES2；关闭 LLVM、其他 GPU 驱动、Vulkan、桌面 OpenGL、X11、Wayland 和视频编解码。
- 安装到 `/usr/lib/lilygo-ui/mesa-vc4/`，与系统 Mesa 并存。
- DEB 只包含运行库、许可证和构建记录；不包含开发头文件，不修改系统动态库配置，不自动启用服务。
- 目标系统提供 VC4 DRM 内核驱动。应用使用这套 GBM/EGL/GLES2 库时，须具备对应的 GLES 渲染支持。

## 构建与安装

在 Linux 或 macOS 上准备支持 `runtime` 和 `script` 后端的 LPM、Python 3.12+（含 `venv`，可用 `uv` 或 `pip`）、本机 C/C++ 编译器、AArch64 Linux 交叉工具链、`pkg-config`、Flex、Bison 3+ 和 `dpkg-deb`。在仓库根目录直接运行：

```sh
lpm pack
```

首次构建需要联网，无需创建 `.lpm/vc4.toml`。脚本会准备 Python 构建环境，下载并校验 CM0 BSP 0.1.0、配套的 ARM64 `zlib1g-dev` 和 Mesa 源码包。依赖缓存在 `.cache/`，完整缓存可离线复用。删除 `.lpm/` 不会清空缓存；清空 `.cache/` 后可联网重建。

`dist/` 中会生成 `lilygo-ui-mesa-vc4_0.1.0_arm64.deb`、ELF 检查报告、包文件清单、发布元数据和 SHA-256 校验文件。已有同名产物时，改用 `lpm pack --output dist/rebuild` 等新的输出目录。手动构建及离线准备见[构建文档](docs/build.md)。

将 DEB 复制到目标板后安装：

```sh
sudo apt install ./lilygo-ui-mesa-vc4_0.1.0_arm64.deb
```

安装后由产品配置选择是否使用私有库。[systemd 配置示例](examples/systemd/50-vc4-runtime.conf)适用于 Launcher 及其启动的应用；[构建文档](docs/build.md#activation-and-target-validation)说明启用、验证和回退方法。新构建和新打包版本须完成目标板验证后再纳入正式镜像。

## LPM 工作流

包版本必须为 `x.x.x`，每段一位数字。直接运行 Python 工具也读取同一个 `lpm.toml`。

```sh
lpm test
```

`lpm test` 仅用 Python 标准库，不下载依赖，默认报告为 `.lpm/test-results.xml`；
`lpm test --report /path/to/results.xml` 可改变位置。即使 LPM 自身使用 Python 3.11，
工作流也会查找已安装的 Python 3.12+，无需重装 LPM。

`.lpm/vc4.toml` 仅用于本机覆盖，可参考[配置示例](config/vc4.example.toml)，
例如只写 `jobs = 4`。相对路径从仓库根目录解析。显式指定的 `sysroot` 必须包含
目标平台的 libdrm 和 zlib 开发文件，脚本不会修改它。显式指定的 `python` 须已装好
构建依赖。切回默认配置只需移走 `vc4.toml`，无需删除目标板设置。

`lpm pack --output /path/to/packages` 可指定产物目录。已有同名产物不会覆盖；
重新打包时选择新的输出目录，正式更改包内容时递增 `project.version`。
`lpm deploy` 仅上传与配置匹配的 DEB，并通过 `apt-get` 安装。
运行库不提供模拟器，因此不支持 `lpm start/stop`；它支持 runtime 的元数据和
发布流程。先完成本地打包并核对生成的 `.release.json` 与 `.sha256`，然后可提交
到 `packages`：

```sh
lpm metadata --format publish-json
lpm publish --runtime dist/lilygo-ui-mesa-vc4_0.1.0_arm64.deb
```

发布命令会把 runtime 记录提交到 `runtimes/lilygo-ui-mesa-vc4/` 并创建审核用的
Pull Request；它需要已登录 GitHub 的 LPM、可访问 GitHub API 的网络和创建 Fork/PR
所需的权限。私有库的服务启用仍由产品配置负责。

## 系统镜像

pi-gen 消费固定版本的 DEB 和 `.release.json`，先核对架构、版本与 SHA-256，再安装进镜像。[pi-gen 集成文档](docs/pi-gen.md)提供离线包目录和自定义 stage 示例。

本仓库负责 Mesa 运行库；产品镜像仓库负责包版本清单、其他应用、硬件配置和服务启用。Git 远端、发布托管位置和 APT 软件源由项目维护者另行配置。

## 许可证

Mesa 各文件保留其原始版权和许可证。打包工具附带上游 `docs/license.rst`、`licenses/` 和源文件许可证声明，详见[构建文档](docs/build.md#licensing)。
