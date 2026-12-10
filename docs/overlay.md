# 融合规则

规则写在仓库根目录的 [config.yaml](../config.yaml)。本地字体目录通过命令行参数传入，不写入配置文件。

- 只输出 Light / Regular / Medium 三个静态比例宽字重。
- 只替换 cmap 交集（含西文标点与交集内的 PUA）；不补覆盖字体独有码位，不拷贝其独有私用区字形。
- Source Sans 的轮廓和水平度量按 unitsPerEm 缩放到底本 UPM 后写入；保留文楷的行高、垂直度量和 UVS。
- 在 UPM 对齐之后，覆盖端再按 upm.overlay_optical_scale 绕基线统一放大（当前 1.075，即 7.5%），使 Regular 大写高度对齐文楷自己的西文大写。轮廓、水平度量和迁入的 kern 一起放大；文楷汉字、行高和垂直度量不变。
- 不替换汉字、谚文、中文全角标点（它们通常不在交集内）。
- 新字形名称默认前缀为 `ss.`。
- 不迁移斜体、可变轴、旧版 `kern` 表与 hinting。

## OpenType 特性

由 `config.yaml` 的 `features` 段控制，在文楷原有 GSUB/GPOS 上**追加** Source Sans 的选定查找，不整表替换：

- `import: [liga, kern]`：迁入后由 shaping 默认启用——标准连字（ff / ft / fft）与西文字距。
- `optional: [case, zero]`：可开关。`zero` 把普通 `0` 换成 Source Sans 的 `zero.0s` 斜杠零；**不会**把斜杠零烘焙进默认 U+0030。
- Source Sans 无 `tnum`（默认数字已等宽），不迁入。
- 不支持 `bake_zero`：配置中若写 `bake_zero: true` 会直接报错。
- 明确不迁：`tnum` / `pnum` / `onum`、`calt`、风格集 `ss*`、字符变体 `cv*`，以及 `frac` / 上下标等。

特性所需的未编码备用字形（如连字、`*.case`、`zero.0s`）会额外拷贝并加 `ss.` 前缀；文楷面向 CJK 的特性予以保留。

家族名、字重、上游仓库、资产匹配、缩放、保留名校验、版权与版本拼接都在配置里。菜单家族名为 `SSGW GB`，PostScript 与输出文件名使用无空格的 `SSGWGB`。

## 版本号

对外版本号拼接底本与覆盖端稳定 GitHub Release，用横杠连接；去掉 tag 上的 `v` 前缀，覆盖端再去掉 Adobe 字体包末尾的 `R`。例如底本 `v1.530`、覆盖 `3.052R`，得到 `1.530-3.052`。name 表 nameID 5 写为 `Version 1.530-3.052`，GitHub Release 的 tag 也用这个字符串。发布说明里的覆盖端链接仍指向真实 Release（如 `3.052R`）。

`head.fontRevision` 只能存放 16.16 定点数，无法写入带横杠的版本，默认取底本版本（如 1.530）。完整拼接版本以 name 表为准。

底本与覆盖端都跟随稳定 Release：排除 draft、prerelease，以及 tag 中带 rc、pre、alpha、beta、nightly、snapshot 的版本。覆盖端遵循 Adobe Source Sans 的发布规律：只选 **tag 以 `R` 结尾** 的字体发布（如 `3.052R`，附件含 OTF/TTF/VF/WOFF/WOFF2）；不带 `R` 的标签（如 `3.052`）没有上传的字体包，更像源码，GitHub 自动生成的 Source code zip 不算字体包。另开启 `require_font_assets`，没有可匹配静态 TTF 附件的 Release 会被跳过。
