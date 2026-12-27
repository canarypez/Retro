"""Headless dispatch inputs, planning and report generation."""
import math
from dataclasses import dataclass
from fractions import Fraction

import retro


# All times are minutes since packing starts. Percentages are entered as decimals.
FIELDS = (
    ("任务与装载", (
        ("deadline", "交接截止（分钟）", "480"),
        ("packing", "清点及包装时长（分钟）", "450"),
        ("cold", "当前冷储量（单位）", "14"),
        ("capacity", "可装载上限（单位）", "20"),
        ("life", "冷储半衰期（分钟）", "800"),
        ("reserve", "交接最低储量（单位）", "3"),
        ("target", "目标成功率（%）", "98"))),
    ("班车", (
        ("departure", "固定发车时刻（分钟）", "450"),
        ("truck_time", "成功或退回耗时（分钟）", "10"),
        ("truck_cost", "装卸损耗（单位）", "2"),
        ("truck_pct", "交付成功率（%）", "75"))),
    ("专车", (
        ("open", "最早发车时刻（分钟）", "450"),
        ("close", "最晚发车时刻（分钟）", "460"),
        ("courier_time", "运输耗时（分钟）", "20"),
        ("courier_cost", "装卸损耗（单位）", "5"),
        ("direct_pct", "直接调用成功率（%）", "95"),
        ("backup_pct", "班车失败后调用成功率（%）", "95"))),
)
DEFAULT = {k: v for _, fields in FIELDS for k, _, v in fields}
LABEL = {k: label for _, fields in FIELDS for k, label, _ in fields}
ACTION = {"pack": "清点并包装", "truck": "装班车", "direct": "直接调用专车",
          "backup": "调用备用专车", "wait_dock": "在站台等待", "wait_return": "等待备用专车"}
STATE = {"packing": "包装区", "dock": "站台", "returned": "班车退回", "received": "收货点", "lost": "运输失败"}


def inputs(raw):
    values = {}
    for k in DEFAULT:
        try:
            s = str(raw[k]).strip()
            if k.endswith("_pct") or k == "target":
                value = Fraction(s) / 100
                if not 0 <= value <= 1 or (k == "target" and value == 0):
                    raise ValueError
            elif k in ("cold", "capacity", "life", "reserve", "truck_cost", "courier_cost"):
                value = float(s)
                if not math.isfinite(value) or value < 0 or (k == "life" and value == 0):
                    raise ValueError
            else:
                value = int(s)
                lower = int(k in ("deadline", "truck_time", "courier_time"))
                if not lower <= value <= 1000:
                    raise ValueError
            values[k] = value
        except (KeyError, ValueError, TypeError, ZeroDivisionError):
            raise ValueError(f"请检查「{LABEL[k]}」的数值。") from None
    if values["capacity"] < values["cold"]:
        raise ValueError("装载上限必须至少等于当前储量。")
    if values["open"] > values["close"]:
        raise ValueError("专车最晚发车时刻必须在最早时刻之后或与其相同。")
    return values


def model(v, routes="both"):
    start = "packing" if v["packing"] else "dock"
    lines = [f"start {start}", f"horizon {v['deadline']} by", "want received",
             f"resource cold {v['cold']} half {v['life']}", f"reserve received cold={v['reserve']}",
             "wait wait_dock dock", "wait wait_return returned"]
    if v["packing"]:
        lines += ["rule pack packing -> dock weight 1", f"duration pack {v['packing']}"]

    def transport(name, src, fail, probability, duration, cost, first, last):
        dst = "received" if probability else fail
        lines.extend([f"rule {name} {src} -> {dst} weight 1 cold={cost}",
                      f"duration {name} {duration}", f"window {name} {first} {last}"])
        if 0 < probability < 1:
            lines.append(f"risk {name} {1-probability} -> {fail}")

    if routes != "courier":
        transport("truck", "dock", "returned", v["truck_pct"], v["truck_time"],
                  v["truck_cost"], v["departure"], v["departure"])
    if routes != "truck":
        for name, src, pct in [("direct", "dock", "direct_pct"), ("backup", "returned", "backup_pct")]:
            transport(name, src, "lost", v[pct], v["courier_time"], v["courier_cost"], v["open"], v["close"])
    return retro.parse("\n".join(lines))


def pct(x):
    return f"{float(x)*100:.4f}".rstrip("0").rstrip(".") + "%"


@dataclass
class Plan:
    raw: dict
    load: float
    extra: int | None
    comparison: list
    nodes: list
    summary: str

    def step(self, i):
        node = self.nodes[i]
        tick = node["tick"]
        action = node.get("action")
        # Collapse deterministic waiting into one dispatch instruction.
        while action in ("wait_dock", "wait_return") and node.get("action") == action:
            node = self.nodes[node["outcomes"][0]["node"]]
        prefix = f"等待至第 {node['tick']} 分钟，" if node["tick"] != tick else ""
        if "action" in node:
            instruction = prefix + ACTION[node["action"]]
        else:
            instruction = "完成交接" if node["status"] == "accepted" else "未完成合格交接"
        text = f"第 {tick} 分钟 · {STATE[self.nodes[i]['state']]} · 冷储量 {self.nodes[i]['balances']['cold']:.3f}\n{instruction}"
        if "cold" in node.get("reserve_margins", {}):
            text += f"（交接余量 {node['reserve_margins']['cold']:+.3f}）"
        options = [(f"{STATE[self.nodes[e['node']]['state']]} · {pct(Fraction(e['probability']))}", e["node"])
                   for e in node.get("outcomes", [])]
        return text, options

    def report(self):
        lines = ["冷链转运调度单", self.summary, "", "调度分支"]
        pending = [0]
        seen = set()
        while pending:
            i = pending.pop(0)
            if i in seen:
                continue
            seen.add(i)
            text, branches = self.step(i)
            lines.append(f"[{i}] {text}")
            for label, child in branches:
                lines.append(f"    {label} → [{child}]")
                pending.append(child)
        lines.extend(["", "输入参数", *(f"{LABEL[k]}：{self.raw[k]}" for k in DEFAULT)])
        return "\n".join(lines)


def calculate(raw):
    v = inputs(raw)
    models = [model(v, mode) for mode in ("truck", "courier", "both")]
    curves = [retro.primary_frontier(m, retro.Budget(timeout=20))[0] for m in models]

    def value(curve, load):
        return next(p for boundary, p in reversed(curve) if boundary <= load)

    initial = v["cold"]
    target = v["target"]
    required = next((b for b, p in curves[-1] if p >= target), None)
    # Find a purchasable whole-unit addition using Retro's own sizing semantics.
    cap = math.floor(v["capacity"] - initial)
    if cap > 2**53:
        raise ValueError("可增配数量超过 Retro 的整数定容范围。")
    extra = retro.size_resource(models[-1], "cold", target, cap)
    load = initial + (extra if extra is not None else cap)
    comparison = [(value(curve, initial), value(curve, load)) for curve in curves]
    selected = models[-1]._replace(pools={"cold": (load, v["life"])})
    nodes = []
    retro.policy(selected, nodes_out=nodes)
    if extra is None:
        heading = f"装载上限内达不到 {pct(target)}；以下为装载 {load:g} 单位时的预案。"
    else:
        heading = f"达到 {pct(target)} 目标：增配 {extra} 单位，装载 {load:g} 单位。"
    rows = [heading, "", "运输方案             当前装载  →  预案装载"]
    for name, (a, b) in zip(("仅班车", "仅专车", "可按结果改派"), comparison):
        rows.append(f"{name}：  {pct(a)}  →  {pct(b)}")
    rows.append("\n达到目标的初始储量门槛：" + (repr(required) if required is not None else "当前运输条件下无解"))
    return Plan(dict(raw), load, extra, comparison, nodes, "\n".join(rows))

