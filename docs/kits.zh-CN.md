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

## HX1 和五金

[HX1 改件和安装表](https://github.com/ustcredapple-dotcom/HKSOP-Library/tree/main/engineering/fittings) 按工位提供腰槽、支架、杆件、已有五金及新增五金。不要将旧版固定孔支架和 HX1 杆件混用。按下面的例子生成一个双轴镜架，再做独立检查。

```sh
hksop-creator assemble-kits drives uma1-r10-mt-am1s5-h2-45 --root "$lib" --cache sources
hksop-creator check-fittings drives --root "$lib" --all-parts
hksop verify drives --kits "$lib"
```

电机版本一律待复核。首行退出码 1 时继续查看报告和运行其余命令。全量回放可增加 --compress-step 逐套保存 ZIP。核验程序会检查压缩文件和内部的 STEP、改件摘要、硬件绑定和数量。fittings.counts.pending 是尚未定位的已登记五金数量。board_trial 是按假定伸入量放置的板侧螺钉数量。未列入原始 BOM 的附件还需独立核对。

1.20.1 同步了 28 个转接板螺钉方向和两类双倒角支架的 44 处座面。LC2M 三个安装角的侧板需配合本版桥板一并更新。复核所有套件时运行以下命令。结果中的 added 是新增件数量，relocated 是移位的原有电机螺钉数量。exceptions 仅表示名义螺杆完全落在声明的接收区域内。overlap、unknown 和各套 report.json 中仍未定位的 pending 均须检查，不能用 verify 的通过标记代替。

```sh
hksop-creator check-fittings all-kits --root "$lib" --all-parts --workers 3 > contacts.json
```
