# 四库装配回放

在新的空目录安装。需要 Git 和 Python 3.12，首次装配需要联网。版本依赖以本版 Layer 和 Creator 的 pyproject.toml 为准。使用更新版时，先检查各仓库版本兼容性。

```sh
for repo in HKSOP-Language HKSOP-Library HKSOP-Creator HKSOP-Layer
do
  git clone --depth 1 "https://github.com/ustcredapple-dotcom/$repo.git"
done
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install "cadquery-ocp==8.0.1.1.0" "numpy>=1.26"
python -m pip install --no-deps ./HKSOP-Language ./HKSOP-Library ./HKSOP-Creator ./HKSOP-Layer
python -m pip check
lib=HKSOP-Library/engineering
hksop audit-library "$lib"
hksop-creator assemble-kits mirror adjustable-1-45 --root "$lib" --cache sources
hksop verify mirror --kits "$lib"
```

用 CAD 打开 mirror/adjustable-1-45/assembly.step。换用新输出目录，第二个参数可填写其他套件 ID，也可以用 --all 覆盖[装配目录](https://github.com/ustcredapple-dotcom/HKSOP-Library/blob/main/engineering/assemblies/README.md)全部目标。全量测试会下载较多文件，另需数 GB 输出空间。保留厂家缓存和结果目录，按许可范围本地使用。

```sh
hksop-creator assemble-kits all-kits --all --root "$lib" --cache sources --workers 3
hksop verify all-kits --kits "$lib"
```

全量存在缺项时第一条命令会以状态 1 退出。仍应核验文件和查看 all-kits/index.json。verify 通过表示结果文件完整，是否每一套都成功另看 counts 和 all_geometry_reproduced。可将单个装配结果与光路工位按 ID 对照，实际装到面包板前仍需核定源坐标到安装基准的变换。不要将 review.step 或 partial.step 作为可安装原件导入。
