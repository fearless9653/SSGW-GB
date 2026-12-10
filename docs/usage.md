# 本地运行与工作流

## 依赖

```bash
python -m pip install -r requirements.txt
```

需要能访问 GitHub（下载上游 Release）。可选设置 `GITHUB_TOKEN` 或 `GH_TOKEN` 以提高 API 限额。

## 常用命令

从 GitHub 下载并融合、校验：

```bash
python -m ssgw build --out-dir build/out --cache-dir build/cache --manifest build/manifest.json
```

只用本地已有 TTF：

```bash
python -m ssgw build --base-dir <文楷目录> --overlay-dir <SourceSans3 目录> --base-version 1.530 --overlay-version 3.052
```

只解析将发布的版本号（不下载字体）：

```bash
python -m ssgw version
```

指定上游 tag：

```bash
python -m ssgw build --base-tag v1.530 --overlay-tag 3.052R
```

覆盖端请使用带字体附件的 tag（如 `3.052R`）。若指定的 tag 没有可匹配的静态 TTF，命令会报错而不是静默用源码包。

## 输出

默认写到 `build/out/`（已 gitignore）：

- `SSGWGB-Light.ttf` / `SSGWGB-Regular.ttf` / `SSGWGB-Medium.ttf`
- `OFL.txt`
- `intersection-*.txt`
- `RELEASE_NOTES.md`（构建校验通过后）

## CI

[`.github/workflows/release.yml`](../.github/workflows/release.yml) 每天检查上游稳定 Release；若拼接版本尚无本仓库对应 Release，则构建、校验并发布。需自行配置远程仓库后才会生效；本工具不会替你 push。
