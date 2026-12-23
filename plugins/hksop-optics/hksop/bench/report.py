"""Static engineering report. Identifiers and evidence are always escaped."""

from html import escape
from importlib.resources import files


def fmt(v, n=4):
    if v is None:
        return "—"
    if isinstance(v, (list, tuple)):
        return " / ".join(fmt(x, n) for x in v)
    if isinstance(v, str):
        return v
    if not v:
        return "0"
    return format(float(v), f".{n}f") if abs(v) >= 10 ** (-n) else format(float(v), ".3e")


def pct(v):
    return f"{float(v) * 100:.1f}%" if v is not None else "—"


def table(names, rows):
    def tr(row, tag):
        return "<tr>" + "".join(f"<{tag}>" + escape(str(x)) + f"</{tag}>" for x in row) + "</tr>"

    head = tr(names.split(), "th")
    body = "".join(tr(row, "td") for row in rows)
    if not body:
        return '<p class="muted">本项无记录</p>'
    return (
        '<div class="scroll"><table><thead>'
        + head
        + "</thead><tbody>"
        + body
        + "</tbody></table></div>"
    )


def detail(title, content):
    return "<details><summary>" + escape(title) + "</summary>" + content + "</details>"


def page(data, machine):
    s = data["summary"]
    inventory = data["inventory"]
    jobs = data["handoff"]["jobs"]
    routes = data["realization"]["routes"]
    fields = data["fields"]
    output = []

    def section(tag, title, content):
        output.append(
            f'<section id="{tag}"><h2>' + escape(title) + "</h2>" + content + "</section>"
        )

    def comparisons(items):
        return table(
            "原始分量 单位 目标 正算 残差 满足",
            (
                (
                    v["source"],
                    v["unit"],
                    fmt(v["target"], 10),
                    fmt(v["actual"], 10),
                    fmt(v["residual"], 9),
                    "是" if v["satisfied"] else "否",
                )
                for v in items
            ),
        )

    def needs(k):
        return data["stock_gaps"].get(k) or jobs[k].get("reason") or "核对回执"

    cards = [
        ("输出端口", s["targets"], f"{s['fields']} 个分量 · {len(s['misses'])} 个超差"),
        (
            "原件实例",
            s["original_kit_instances"],
            f"{s['optical_stations']} 个光学工位 · {s['carriers']} 块载板",
        ),
        (
            "Creator 回执",
            f"{s['acknowledged']} / {s['requested']}",
            f"{len(s['returned'])} 件返回 · {len(s['missing_optics'])} 个光学缺件 · {len(s['support_requests'])} 个支撑需求",
        ),
        (
            "光束接触对",
            s["tube_contacts"],
            f"{s['unknown_beam_tests']} 对未决 · 材料待核",
        ),
    ]
    hero = "".join(
        "<div><small>" + k + "</small><b>" + str(v) + "</b><small>" + note + "</small></div>"
        for k, v, note in cards
    )
    lead = (
        "<p>本页记录一个名义工作点。原题给出目标和结构，输入光场、透镜焦距、射频角度、镀膜、功率和安装接口均需另行落实。"
        "回放只证实结果可重算。模型内包含待核原件和用于检查的组合件，存在未闭合的光机条件。</p>"
    )
    if s["undelivered"]:
        lead += (
            '<p class="warn">交接未完成。尚未送达 ' + escape("、".join(s["undelivered"])) + "</p>"
        )
    if not s["original_kit_instances"]:
        lead += '<p class="warn">未取得原件实例。检查本地 Library 挂载、版本和资产清单。</p>'
    if s["misses"]:
        lead += comparisons(v for v in fields if not v["satisfied"])
    lead += detail("全部原始分量与正算结果", comparisons(fields))
    lead += detail(
        "输入坐标及世界坐标变换",
        table(
            "端口 类型 参考面 原坐标系 平移量/mm 世界作用点/mm 单位方向",
            (
                (
                    k,
                    v["role"],
                    v["anchor"],
                    v["frame"],
                    fmt(v["frame_shift_mm"]),
                    fmt(v["world_mm"]),
                    fmt(v["axis"], 7),
                )
                for k, v in data["coordinates"].items()
            ),
        ),
    )
    section("contract", "01　原题与工作点", lead)

    content = (
        "<p>原件按唯一工位计数。只有安装几何符合且不存在已知缺口的工位留在标准分支。"
        "原件待核的工位可能既有 STEP 也有工单，不能重复相加。未能制作的工位仅显示红色位置标志。</p>"
    )
    if s["returned"]:
        rows = []
        for k in s["returned"]:
            rec = jobs[k]
            v = rec["settings"]
            x = data["assembly"]["instances"]["Station/" + k]
            check = x["measurements"]
            rows.append(
                (
                    k,
                    " + ".join(rec["controls"]),
                    fmt([v["x"], v["y"]], 6),
                    fmt([v["yaw"], v["pitch"]], 6),
                    fmt(check["target_error_mm"], 7),
                    len(check["mounting_holes_mm"]),
                    x["solids"],
                )
            )
        content += table("回填工位 原始微调块 X/Y位移/mm 偏航/俯仰/° 读回靶差/mm 脚孔 实体", rows)
        content += '<p class="warn">返回件只供复核。读回误差按 STEP 名义几何计算，未测量锁紧、重复定位精度、光轴或实物干涉。</p>'
        for k in s["returned"]:
            rec = jobs[k]
            content += (
                "<p><b>"
                + escape(k)
                + '</b>　<a href="checked/'
                + escape(rec["model"])
                + '">原件组合 STEP</a>　<a href="checked/'
                + escape(rec["report"])
                + '">机构检查</a></p>'
            )
            content += (
                "<ul>"
                + "".join("<li>" + escape(v) + "</li>" for v in rec.get("issues", []))
                + "</ul>"
            )
    if s["missing_optics"]:
        content += table(
            "缺少实体 作用点/mm 原因 请求的俯仰/°",
            (
                (
                    k,
                    fmt(machine["stations"][k]["center_mm"]),
                    needs(k),
                    fmt(jobs[k].get("settings", {}).get("pitch")),
                )
                for k in s["missing_optics"]
            ),
        )
    content += detail(
        "按工位核对原件、工单和支持条件",
        table(
            "物理工位 标准器件ID 载板 世界作用点/mm 几何状态 交接或缺口",
            (
                (
                    k,
                    x.get("record", "—"),
                    x.get("board") or machine["stations"][k].get("board", "—"),
                    fmt(x.get("center_mm") or x.get("target_mm")),
                    x["state"],
                    needs(k) if k in jobs else "保留标准件",
                )
                for k, x in inventory.items()
            ),
        ),
    )
    content += (
        '<p><a href="checked/creator-request.json">交接清单</a>　<a href="checked/creator-receipt.json">逐站回执</a>　<a href="model/registration.json">STEP 读回与原件指纹</a></p>'
        if s["requested"]
        else ""
    )
    section("parts", "02　标准件与 Creator 交接", content)

    content = (
        "<p>每条独立输入臂先过双轴镜，以偏振分光棱镜取样送到本臂探测器，主束经过第二块双轴镜再离开本臂。"
        "两镜的水平和俯仰响应按实际间距在出口一阶线性化。秩为 4 表示四项小偏差可局部独立控制，量程、精度、可达性仍需检查。</p>"
    )
    content += table(
        "输入板 服务对象 光源 第一镜→第二镜 镜距/mm 响应秩 取样→探测器 复测面/mm",
        (
            (
                k,
                "、".join(row["targets"]),
                row["source"],
                " → ".join(row["pair"]),
                fmt(data["controls"][k]["mirror_spacing_mm"], 2),
                data["controls"][k]["rank"],
                row["tap"] + " → " + row["detector"],
                fmt(row["calibration_plane_mm"]),
            )
            for k, row in data["meters"].items()
        ),
    )
    content += (
        "<p>分别遮断其余输入，在本臂第二镜后的复测面用移入式功率计核对。分光读数受偏振、波长、暗信号、透射比、探测器响应与饱和限制，"
        "不覆盖第二镜、后续合束或公共段损耗。移走功率计后逐色复核公共出口。目标功率需按各路暗信号、响应度、取样比例和下游透过率标定。</p>"
    )
    content += detail(
        "端口、共用器件与回程顺序",
        table(
            "原端口 同一输入矢量 回程起点 物理顺序",
            (
                (k, row["source"], row["incident"] or "—", " → ".join(row["stations"]))
                for k, row in routes.items()
            ),
        ),
    )
    content += detail(
        "焦距、移频与光斑条件",
        table(
            "工位 镜片所需焦距/mm 移频/MHz与所需偏角/° 包络直径估计/mm 名义规格/mm",
            (
                (
                    key,
                    "、".join(x["port"] + " " + fmt(x["focal_length_mm"]) for x in row["lenses"])
                    or "—",
                    "、".join(
                        k + " " + fmt([v["order_shift_mhz"], v["angle_deg"]], 6)
                        for k, v in row["orders"].items()
                    )
                    or "—",
                    fmt(row["required_diameter_mm"]),
                    fmt(row["nominal_diameter_mm"]),
                )
                for key, row in data["prescriptions"].items()
            ),
        ),
    )
    content += (
        "<p>透镜使用一阶薄透镜模型，未提供的入射模式由目标反求。每个共用光源和波长只采用一组入射模式，回程沿用正程输出。"
        "机架与镜片规格不能证明实际有效通光口径、镀膜范围、像差、成像数值孔径、工作距离、相机焦面或衍射效率。</p>"
    )
    if data["corrections"]:
        content += "<h3>仍待实现的差分传递</h3><p>将残差反推到相应工位。表列倍率和等效漂移描述需要的分阶或分色模式变换，未写入正算，保持主光线与另一路不变。</p>"
        content += table(
            "端口 工位 轴 所需倍率 等效漂移/mm",
            (
                (
                    port,
                    row["station"],
                    axis,
                    fmt(v["magnification"], 9),
                    fmt(v["effective_drift_mm"], 8),
                )
                for port, row in data["corrections"].items()
                for axis, v in row["axes"].items()
            ),
        )
    section("control", "03　独立调节、功率监测与共路传递", content)

    routing = data["routing"]
    content = (
        f"<p>按 XY 投影长度计算，板内沿孔阵横竖的比例为 <b>{pct(s['on_board_axial_fraction'])}</b>，"
        f"内部主段沿世界横竖的比例为 <b>{pct(s['internal_axial_fraction'])}</b>。"
        "偏离最近主轴不超过 0.1° 记为平行。相同光段合并，端口末段、相机终段与诊断支路另查。小底座可按法线单独转角。</p>"
        f"<p>包含监测和回程的有限三维光段中，发现 {s['unrelated_crossings']} 处异模块交叉，"
        f"{s['input_crossings']} 对同模块独立输入相交，{s['projection_only_pairs']} 对只在俯视图交叉。"
        "相同连接点、共路段和样品原点 10 mm 邻域分开统计。多色与往返可重复访问同一位置。</p>"
    )
    for event in routing["unrelated_crossings"]:
        labels = sorted({a for x in event["visits"] for a in x["targets"]})
        content += (
            "<h3>"
            + escape(" × ".join(labels))
            + "</h3><p>交点 "
            + escape(fmt(event["point_mm"]))
            + " mm。邻近工位距离如下。</p>"
        )
        content += table(
            "位置 类型 中心距离/mm",
            ((a["key"], a["kind"], fmt(a["distance_mm"])) for a in event["closest_ends"]),
        )
        content += (
            "<p>排板已尝试换入射边和两组联动换位，保留此交叉待复核。光线相交本身不等于遮挡。若需移出，"
            "需在交点与固定端面之间容纳新的折转机构，核对现有底座、接收头、净空及复准空间。维护时隔离另一光路，逐路检查。</p>"
        )
    content += detail(
        "按板面和世界坐标查看每一段",
        table(
            "光段 XY长度/mm 偏离世界轴/° 所在板 偏离板轴/°",
            (
                (
                    k,
                    fmt(v["length_xy_mm"]),
                    fmt(v["global_deg"]),
                    v["board"] or "—",
                    fmt(v["local_deg"]),
                )
                for k, v in routing["angles"].items()
            ),
        ),
    )
    section("angles", "04　板面方向与异路交叉", content)

    content = (
        "<p>单元由载板、输入头、第一镜、分光器、监测器和第二镜整体随行。后续共路件保持固定。扫掠在读回实体的外包盒上计算，"
        "把未建模工位的预留占区也当作障碍。孔阵对位仅作定位依据，未验证螺纹、销钉、载荷、线缆、实际工具或手部空间。</p>"
    )
    for key, item in data["service"].items():
        if not item["proven"]:
            continue
        v = item["clear_sweep"]
        content += "<h3>" + escape(key) + "</h3>"
        content += (
            "<p>母板三孔 XY 候选为 "
            + escape("、".join("(" + fmt(p, 2) + ")" for p in item["noncollinear_sites_mm"]))
            + " mm。载板局部出口 "
            + fmt(item["local_port_mm"])
            + " mm，世界出口 "
            + fmt(item["port_mm"])
            + " mm，方向 "
            + fmt(item["direction"])
            + "。</p>"
        )
        content += (
            "<ol><li>记录出口近、远两面光斑及本路功率。隔离光源、断开连接、解除固定。</li><li>沿 "
            + fmt(v["prelift_mm"], 2)
            + " mm 预抬，再沿 "
            + fmt(v["travel_mm"], 2)
            + " mm 移出。</li><li>按相反次序回装到原三孔和同一刚体变换。先对准近面，再检查远面，交替调两镜恢复两面中心与方向。最后逐路复测功率，不移动共路器件。</li></ol>"
        )
    content += table(
        "载板 随行工位 STEP孔数 母板接口 连续退出 缺口或限制",
        (
            (
                k,
                " · ".join(x["members"]),
                x.get("readback_bores", "—"),
                "、".join(a["frame"] for a in x.get("observed_interfaces", [])) or "待转接",
                "几何候选" if x["proven"] else "未证实",
                "、".join(x["missing"])
                if x.get("missing")
                else "缺少三个独立孔位"
                if not x["noncollinear_sites_mm"]
                else "载板脚孔待查"
                if x.get("missing_foot_bores") or x.get("unmatched_kit_foot")
                else "机械与连接待核"
                if x["proven"]
                else "候选路径有占区重叠",
            )
            for k, x in data["service"].items()
        ),
    )
    content += detail(
        "随行原件的落座与脚孔",
        table(
            "原件工位 脚孔数 缺少对孔 底面偏差/mm 闭合状态",
            (
                (
                    k,
                    len(x["expected_xy_mm"]),
                    len(x["missing"]),
                    fmt(x["base_error_mm"], 7),
                    "闭合" if x["closed"] else "含开放表面",
                )
                for k, x in data["feet"].items()
            ),
        ),
    )
    content += "<h3>载板与原始机架之间的安装依据</h3>"
    content += (
        "<p>每块载板从底面向下查找覆盖占区的候选孔阵。无同高接触或孔位不匹配时，"
        "将支撑单独交接。高度差以原坐标计算。候选孔阵不证明该面允许承载。"
        "柱状预留区只用于提示可能的阻挡，未把它当作支撑实体。孔距、螺纹和实际承载仍须确认。</p>"
    )

    def interface_row(k, x):
        p = x["proposal"] or {}
        risk = x.get("risks", {})
        return (
            k,
            p.get("frame", "—"),
            fmt(p.get("gap_mm")),
            len(p.get("coincident_xy_mm", [])),
            x["job"] or "共面孔阵候选",
            len(risk.get("fixture", [])),
            len(risk.get("boards", [])),
            len(risk.get("beams", [])),
        )

    content += table(
        "载板 候选支撑 高度差/mm 同轴孔数 支撑工单 机架占区 载板占区 光线占区",
        (interface_row(k, x) for k, x in data["interfaces"].items()),
    )
    section("service", "05　抽出与原位回装", content)

    geo = data["geometry"]
    names = data.get("reference_names", {})
    rows = geo["beams"]["results"]

    def contact(item):
        key = item["object"]
        ray = item["id"]
        info = data["profile"][ray]
        return (
            info["port"],
            ray,
            key + " " + names.get(key, ""),
            fmt(item["radius_mm"]),
            fmt(item.get("axis", {}).get("mm")),
            fmt(item.get("axis_reserve_mm")),
            info["basis"],
        )

    content = (
        "<p>逐段与机架和无关的已建模器件做有限圆柱检查，排除本段两端器件。已给高斯参数时取端点较大的 1.5 倍光斑半径再加 0.1 mm。"
        "缺少光束参数时暂按 1.5 mm 半径筛查，实际尺寸未知。轮廓高亮只表示走向。"
        "接触计数按光段与部件配对，包含可能允许通过的光学窗口，须复核材料和孔径。负余量表示半径超过最近轴距。</p>"
    )
    if s["unresolved_beams"]:
        content += (
            '<p class="warn">未参与计算的光段 ' + escape("、".join(s["unresolved_beams"])) + "</p>"
        )
    relevant = [x for x in rows if x["state"] == "contact"]
    titles = "原端口 光段 部件 半径/mm 轴距/mm 余量/mm 依据"
    content += table(titles, (contact(x) for x in relevant))
    content += detail(
        "邻近和未决项",
        table(titles, (contact(x) for x in rows if x["state"] != "contact")),
    )
    b = geo["bodies"]
    content += (
        f"<p>按装配实例与原始机架核查 {b['pairs']} 对实体占区，包围盒初筛后详查 {b['tested']} 对。"
        f"{s['pairs_intersecting']} 对检出交叠，{s['pairs_indeterminate']} 对证据不足。"
        "未覆盖原机架内部、套件内部、未建结构、动态操作和工作端点透射。Creator 组件内部干涉另见原工单。</p>"
    )
    content += detail(
        "实体对复核明细",
        table(
            "对象 检查次数 交叠实体对 未决项",
            (
                (
                    " × ".join(x["pair"]),
                    x["tests"],
                    len(x["intersections"]),
                    len(x["indeterminate"]),
                )
                for x in b["results"]
            ),
        ),
    )
    failures = s["partial_frame_displays"]
    singular = [k for k, x in data["assembly"]["instances"].items() if x.get("unmeshed_zero_area")]
    content += (
        "<p>机架原始 STEP 共 "
        + str(s["frame_instances"])
        + " 个实例。"
        + str(len(failures))
        + " 个机架实例有非零面积的面未通过显示检查，预览保留其原边界。"
        + str(len(singular))
        + " 个装配实例有未显示的零面积面。网格仅用于浏览，几何计算沿用原始曲面和实体。</p>"
    )
    content += detail(
        "机架显示缺面与退化面",
        table(
            "机架实例 末级名称 缺面数 退化面数",
            (
                (
                    k,
                    names.get(k, ""),
                    len(x["failed_faces"]),
                    len(x["unmeshed_zero_area"]),
                )
                for k, x in data["frame_display"].items()
            ),
        ),
    )
    section("clearance", "06　净空、实体与显示限制", content)
    return (
        files(__package__)
        .joinpath("report.html")
        .read_text(encoding="utf-8")
        .replace("REPORT_METRICS", hero)
        .replace("REPORT_SECTIONS", "".join(output))
    )
