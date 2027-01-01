"""显式填写的实验指标。数字始终作为十进制字符串传输和保存。"""
import re
import unicodedata
from decimal import Decimal, localcontext, ROUND_HALF_UP

DIRECTIONS = {"higher": "越高越好", "lower": "越低越好"}
MAX_METRICS = 10


def _text(value, limit, label):
    if not isinstance(value, str):
        raise ValueError(f"请填写{label}")
    s = unicodedata.normalize("NFC", value.strip())
    if (not 1 <= len(s) <= limit or not s.isprintable()):
        raise ValueError(f"{label}须为 1 至 {limit} 字的单行文本")
    return s


def _number(value, label):
    s = _text(value, 32, label)
    if not re.fullmatch(r"[+-]?(?:[0-9]{1,15}(?:\.[0-9]{1,12})?|\.[0-9]{1,12})", s):
        raise ValueError(f"{label}请填普通十进制数，整数最多 15 位，小数最多 12 位。单位请单独填写")
    return s


def validate(data):
    if not isinstance(data, dict):
        raise ValueError("实验指标格式无效")
    protocol = _text(data.get("protocol"), 160, "测试条件")
    rows = data.get("metrics")
    if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_METRICS:
        raise ValueError(f"请添加 1 至 {MAX_METRICS} 项指标")
    names, metrics = set(), []
    for index, row in enumerate(rows, 1):
        if not isinstance(row, dict):
            raise ValueError("指标行格式无效")
        name = _text(row.get("name"), 50, f"第 {index} 项指标名")
        if name in names:
            raise ValueError("同一组内的指标名不能重复")
        names.add(name)
        unit = _text(row.get("unit"), 20, "指标单位")
        if unit == "％":
            unit = "%"
        direction = row.get("direction")
        if not isinstance(direction, str) or direction not in DIRECTIONS:
            raise ValueError(f"请为「{name}」选择优化方向")
        value = _number(row.get("value"), f"「{name}」实测值")
        base = row.get("baseline", "")
        baseline = _number(base, f"「{name}」基线") if base != "" else ""
        metrics.append(dict(name=name, unit=unit, direction=direction, baseline=baseline, value=value))
    return dict(protocol=protocol, metrics=metrics)


def _signed(number):
    if not number:
        return "0"
    value = format(number, "+f")
    return value.rstrip("0").rstrip(".") if "." in value else value


def _change(row, reference):
    with localcontext() as ctx:
        ctx.prec = 64
        base = Decimal(reference)
        diff = Decimal(row["value"]) - base
        effect = diff if row["direction"] == "higher" else -diff
        status = "better" if effect > 0 else "worse" if effect < 0 else "equal"
        unit = "个百分点" if row["unit"] == "%" else row["unit"]
        relative = None
        if base > 0:
            rate = (diff * 100 / base).quantize(Decimal(".01"), rounding=ROUND_HALF_UP)
            relative = _signed(rate) + "%"
            if diff and rate == 0:
                relative = "增幅不足 0.01%" if diff > 0 else "降幅不足 0.01%"
        return dict(status=status, delta=_signed(diff), delta_unit=unit, relative=relative)


def compare(current, prior=None):
    """同名、同单位、同方向、同条件才计算。未提供历史时仅与手填基线比较。"""
    current = validate(current)
    prior = validate(prior) if prior is not None else None
    previous = {m["name"]: m for m in prior["metrics"]} if prior else {}
    counts = dict(better=0, worse=0, equal=0, skipped=0)
    output = []
    for metric in current["metrics"]:
        old = previous.pop(metric["name"], None)
        ref = (old["value"] if old else "") if prior else metric["baseline"]
        note = ""
        if prior and prior["protocol"] != current["protocol"]:
            note = "测试条件不同"
        elif not ref:
            note = "旧版无此指标" if prior else "未填基线"
        elif old and metric["unit"] != old["unit"]:
            note = "单位不同"
        elif old and metric["direction"] != old["direction"]:
            note = "优化方向不同"
        result = dict(status="skipped") if note else _change(metric, ref)
        counts[result["status"]] += 1
        output.append(dict(**metric, **result, reference=ref, ref_unit=old["unit"] if old else metric["unit"],
                           reason=note))
    for old in previous.values():
        counts["skipped"] += 1
        output.append(dict(name=old["name"], unit=old["unit"], direction=old["direction"],
                           reference=old["value"], ref_unit=old["unit"], value="", status="skipped",
                           reason="本次无此指标"))
    return dict(protocol=current["protocol"], prior_protocol=prior["protocol"] if prior else None,
                counts=counts, rows=output)


def summary(report):
    lines = ["测试条件　" + report["protocol"]]
    if report["prior_protocol"] and report["prior_protocol"] != report["protocol"]:
        lines.append("对照条件　" + report["prior_protocol"])
    states = {"better": "改善", "worse": "退步", "equal": "持平"}
    for row in report["rows"]:
        left = f"{row['reference']} {row['ref_unit']}" if row["reference"] else "—"
        right = f"{row['value']} {row['unit']}" if row["value"] else "—"
        change = row["reason"]
        if not change:
            change = f"{states[row['status']]}，变化 {row['delta']} {row['delta_unit']}"
            if row["relative"] is not None:
                change += "，相对变化 " + row["relative"]
        lines.append(f"{row['name']}（{DIRECTIONS[row['direction']]}）　{left} → {right}　{change}")
    return "\n".join(lines)
