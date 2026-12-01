"""V3-only task-depth contract and source-bound numeric comparison recipes.

Deterministic validation against the original evidence and comparison cells.
"""
import copy
import re
import unicodedata

import jsonschema
import pandas as pd

from paper_dataflow.efficient_sft import SLIM_SCHEMA, SLIM_SYSTEM, JOINT_SYSTEM, compact_packets
from paper_dataflow.research_sft.common import canonical, digest, require, strict_json
from paper_dataflow.research_sft.quality import cell_number, numeric_answer_text

VERSION = "research-v3-task-depth-3"
SCHEMA = copy.deepcopy(SLIM_SCHEMA)
SCHEMA["properties"]["candidates"]["items"]["properties"]["sentences"]["maxItems"] = 8
SCHEMA["properties"]["candidates"]["items"]["properties"]["comparison_id"] = {"type": "string"}
# Accept the previous wire contract when inspecting historical replies, but new
# requests never ask the model to duplicate deterministic numeric bookkeeping.
ACCEPT_SCHEMA = copy.deepcopy(SCHEMA)
ACCEPT_SCHEMA["properties"]["candidates"]["items"]["required"].remove("numeric_checks")
del SCHEMA["properties"]["candidates"]["items"]["properties"]["numeric_checks"]
SCHEMA["properties"]["candidates"]["items"]["required"].remove("numeric_checks")
DESIGN_SECTIONS = ("研究假设", "实验对照", "控制变量", "评价指标", "重复与复现", "风险与边界")
GENERATOR_SYSTEM = SLIM_SYSTEM.split("numeric_checks无计算")[0].replace("最多4句", "最多8个完整段落").replace(
    "每条只返回instruction、sentences、numeric_checks。",
    "每条只返回instruction、sentences；数值结果分析另返回comparison_id。不要返回numeric_checks，计算记录由程序构造。") + (
    "实验设计必须逐项回答六个部分：【研究假设】【实验对照】【控制变量】【评价指标】"
    "【重复与复现】【风险与边界】，每部分写出针对本材料的可操作内容，不能只有标题。"
    "所有自行设计的条件都用proposal并逐段标注建议或假设；未知参数明确待确定，不编造已报告值。"
    "不以篇幅代替完整性，事实提取无需扩写。"
    "数值结果分析必须选择comparisons中的comparison_id，另返回comparison_id。"
    "comparisons由程序按原始同表同列单元格生成；不要输出坐标、运算记录或numeric_checks。"
    "每条只能选择一个比较方案且批内不能重复；准确写出两项原始值、带符号差值及指标，"
    "解释在给定条件下意味着什么，并说明局限或不能推断的结论。"
    "数值答案不要重复未单元格核验的表号、年份、模型编号或超参数数字；用原文给定条件指代这些上下文，"
    "实验条件仍须能从input定位，不能把不同条件说成相同条件。"
    "comparison.condition是原表表头与完整原始材料，不是已人工确认的共同实验条件；"
    "需要从原文确认可比条件，无法确认时少生成并说明原因。"
    "不能以单值读取、参数配置或数据集规模介绍冒充结果分析。"
    "comparison_mode=qualitative时只依据给定实验叙述比较方法/消融的表现，给出至少两条有引用的观测、"
    "解释与结论边界；不输出任何阿拉伯数字（包括模型名中的数字），不返回comparison_id。"
    "定性模式不能编造大小、提升幅度或因果解释，证据不能支持比较时返回空候选。"
    "无法生成足量合格候选时少生成，并填写skip_reason；不得凑数或重复。"
)
REVIEW_SYSTEM = JOINT_SYSTEM + (
    "严格核对task_type与实际能力要求。实验设计必须有针对材料的可检验假设、基线/实验组、"
    "控制变量、评价指标、随机性与重复/复现安排、风险边界；缺项或空泛套话时complete不得PASS，"
    "答案匹配和科研训练价值不得超过3分。建议不必来自论文，但必须标明且科学可行。"
    "结果分析按每条样本的comparison_mode审核。两种模式都要求比较两项有原文支持、条件可比的实验观察，"
    "解释差异含义和适用边界。实验设置、方法机制、数据规模、单值读取或空泛建议不能充当实验结果。"
    "numeric：核查比较对象、同一指标、数据集与协议、原值、单位、差值方向和指标分母或统计含义；"
    "条件不同或证据不足时不能作无条件比较。p值不能单独证明效果大小或一致性，失败样本占比不能当作总体准确率。"
    "qualitative：核查原文是否支持两个可区分的结果观察，例如同一评测下两种方法的表现或同一现象的消融差异。"
    "允许用方向、趋势或行为差异表达；没有具体数值、表格或差值不扣分。仅复述一个结论、介绍设置或编造方向，"
    "仍判task_fit或grounded失败。解释应说明观测意味着什么，因果机制需额外证据。"
)


def metric_direction(header):
    text = header.lower()
    if "↑" in text:
        return "higher"
    if "↓" in text:
        return "lower"
    if re.search(r"\b(mse|mae|rmse|wer|cer|perplexity|fid|error|loss|latency|time)\b", text):
        return "lower"
    if re.search(r"\b(accuracy|acc|f1|iou|miou|map|bleu|rouge|psnr|ssim|auc|recall|precision|fps|ndcg|mrr|anls|spl)\b", text):
        return "higher"
    return None


_METHOD_COLUMN = re.compile(
    r"\b(?:method|model|approach|variant|baseline|backbone|encoder|algorithm)s?\b|方法|模型", re.I)
_CONDITION_COLUMN = re.compile(
    r"^(?:dataset|split|benchmark|task|setting|scenario|protocol|budget|shots?|k|resolution|"
    r"backbone|encoder|mode|training data|input size|hardware|sequence length|cc|inference mode|"
    r"数据集|划分|任务|场景|设置|预算|分辨率|骨干|模式)(?:\s*\([^)]*\))?$", re.I)
_NON_RESULT = re.compile(
    r"p[\s-]*value|kendall|friedman|wilcoxon|failure[- ](?:mode|type) distribution|"
    r"^n$|^(?:#?\s*views?|#?\s*shots?|#?\s*samples?|rank|improvement|#wins)(?:\s|$)|"
    r"^(?:dataset (?:statistics|splits?)|hyperparameters?|configuration)\b", re.I)
_RESULT_SIGNAL = re.compile(
    r"results?|performance|accuracy|precision|recall|F1|mAP|mIoU|success rate|latency|"
    r"error|scores?|robustness|throughput|ablation|结果|性能|准确率|召回率|耗时|误差|成功率|消融", re.I)
_OBSERVATION = re.compile(
    r"\b(?:outperform\w*|underperform\w*|exceed\w*|achiev\w*|obtain\w*|"
    r"improv\w*|drop\w*|decreas\w*|increas\w*|report\w*|remain\w*|"
    r"higher|lower|better|worse|comparable|matches)\b|优于|低于|高于|提升|下降|持平|达到|取得|退化", re.I)
_COMPARISON = re.compile(
    r"\b(?:outperform\w*|underperform\w*|baseline\w*|ablation|compared|versus|than|"
    r"comparable|whereas|while|with and without|relative to)\b|相比|对照|优于|低于|高于|消融|持平", re.I)
_NON_OBSERVATION = re.compile(
    r"\b(?:we (?:aim|plan|intend)|we (?:propose|design) to|will evaluate|future work|"
    r"we (?:ask|investigate) whether|research questions?)\b|旨在|拟评估|未来工作|研究问题", re.I)


def comparison_recipes(tables, chunks, limit=3):
    """Rank source-bound comparisons across tables with compatible row conditions."""
    ranked = []
    for table in tables:
        chunk = chunks.get(table["chunk_id"])
        if not chunk or not chunk.get("eligible_for_qa", True):
            continue
        headers = table["header"]
        if not headers or not _METHOD_COLUMN.search(headers[0]):
            continue
        lines = chunk["text"].strip().splitlines()
        caption = next((line for line in reversed(lines) if not line.lstrip().startswith("|")), "")[:600]
        caption = re.sub(r"^\s*table\s+[\w.]+[:.\s]+", "", caption, flags=re.I)
        if _NON_RESULT.search(unicodedata.normalize("NFKC", caption)):
            continue
        conditions = [i for i, h in enumerate(headers[1:], 1) if _CONDITION_COLUMN.search(h.strip())]
        annotated_training = bool(re.search(r"(?:denotes|indicates).{0,100}train", caption, re.I))
        # Some captions encode distinct training data in suffixes on method names.
        method_markers = re.compile(r"[:˚°†‡*]+$")
        reference = re.compile(r"\s*\[\d+\]\s*$")
        for column, header in enumerate(headers[1:], 1):
            if (column in conditions or headers.count(header) > 1
                    or _NON_RESULT.search(unicodedata.normalize("NFKC", header).strip())):
                continue
            direction = metric_direction(header)
            if not direction:
                continue
            groups = {}
            for row, values in enumerate(table["rows"]):
                if len(values) <= max([column, *conditions]) or not values[0].strip() or re.search(
                        r"^(?:improvement|#wins|average|mean|std|提升|均值)\b", values[0].strip(), re.I):
                    continue
                key = tuple(" ".join(values[i].lower().split()) for i in conditions)
                if any(v in {"", "-", "–", "—", "n/a", "na"} for v in key):
                    continue
                raw = values[column].strip()
                try:
                    value = cell_number(raw)
                except (ValueError, ArithmeticError):
                    continue
                marker = method_markers.search(reference.sub("", values[0]).strip()) if annotated_training else None
                groups.setdefault((key, raw.endswith("%"), marker.group() if marker else ""), []).append(
                    (row, values[0].strip(), raw, value))
            for (_, percent, marker), cells in groups.items():
                # Prefer an explicit proposed method and a named baseline over an
                # arbitrary first row, while retaining a distinct comparison pair.
                proposed = [c for c in cells if re.search(r"\bours\b|本文|本方法", c[1], re.I)]
                controls = [c for c in cells if c not in proposed and not re.search(
                    r"^(?:random|chance|oracle)(?:$|\s)", c[1], re.I)]
                anchors = controls or [c for c in cells if c not in proposed] or cells
                if not anchors:
                    continue
                a = next((c for c in anchors if re.search(r"\bbaseline\b|基线", c[1], re.I)), anchors[0])
                for b in (proposed + [c for c in cells if c not in proposed]):
                    if a[1].casefold() == b[1].casefold() or a[3] == b[3]:
                        continue
                    score = (bool(_RESULT_SIGNAL.search(caption)) + bool(conditions),
                             bool(_RESULT_SIGNAL.search(header)),
                             b in proposed, a in controls,
                             bool(re.search(r"\bbaseline\b|基线", a[1], re.I)))
                    ranked.append((score, {
                        "table_id": table["table_id"], "chunk_id": table["chunk_id"],
                        "metric": header, "metric_direction": direction,
                        "baseline": {"row": a[0], "column": column, "name": a[1], "value": a[2]},
                        "comparison": {"row": b[0], "column": column, "name": b[1], "value": b[2]},
                        "difference": format(b[3] - a[3], "f"),
                        "operation": "percentage_points" if percent else "difference",
                        "difference_unit": "百分点" if percent else "table_display_unit",
                        "unit": "%" if percent else "table_display_unit",
                        "condition": canonical({"header": headers, "source_caption": caption,
                                                "matched_row_conditions": {headers[i]: table["rows"][a[0]][i].strip()
                                                                           for i in conditions},
                                                **({"shared_training_marker": marker} if marker else {})}),
                    }))
    ranked.sort(key=lambda entry: entry[0], reverse=True)
    return [{"comparison_id": f"C{i}", **recipe} for i, (_, recipe) in enumerate(ranked[:limit], 1)]


def qualitative_evidence(chunks, paper_id):
    ranked = []
    for chunk in chunks.values():
        section = chunk.get("section", "unknown")
        if (chunk["paper_id"] != paper_id or not chunk.get("eligible_for_qa")
                or chunk.get("contains_table") or section in {"non_content", "introduction", "methods", "experimental_setup"}):
            continue
        text = chunk["text"]
        clauses = re.split(r"(?<=[。！？!?])|(?<=[.])\s+|\n+", text)
        observations = sum(bool(_RESULT_SIGNAL.search(clause) and _OBSERVATION.search(clause)
                                and _COMPARISON.search(clause) and not _NON_OBSERVATION.search(clause))
                           for clause in clauses)
        if observations:
            rank = (section in {"results", "ablation"}, observations, section not in {"abstract", "unknown"})
            ranked.append((rank, chunk["chunk_id"]))
    ranked.sort(key=lambda entry: entry[0], reverse=True)
    return [eid for _, eid in ranked[:3]]


def prepare_packet(packet, tables, chunks):
    packet = copy.deepcopy(packet)
    packet["quality_contract"] = VERSION
    if packet["task_type"] == "experiment_design":
        packet["task_guidance"] += "逐项写出六个标记部分：" + "、".join("【" + s + "】" for s in DESIGN_SECTIONS)
    if packet["task_type"] == "result_analysis":
        recipes = comparison_recipes(tables, chunks)
        packet["comparisons"] = recipes
        if not recipes:
            ids = qualitative_evidence(chunks, packet["paper_id"])
            if not ids:
                return None
            packet["comparison_mode"] = "qualitative"
        else:
            ids = list(dict.fromkeys(r["chunk_id"] for r in recipes))
            packet["comparison_mode"] = "numeric"
        packet["evidence_ids"] = ids
        packet["evidence"] = [{"evidence_id": eid, "label": f"E{i}", "text": chunks[eid]["text"]}
                              for i, eid in enumerate(ids, 1)]
        packet["tables"] = [t for t in tables if t["chunk_id"] in ids]
        packet["task_guidance"] = "仅比较所选comparison_id指定的两个对象和指标，核对同一数据集、协议和单位，解释差异含义与边界。可比性不清楚时跳过；不要扩展到未经核验的其他行列。每条必须填写comparison_id；写出两个对象的原表名称和单元格显示值，差值方向和单位与原表一致。"
        if not recipes:
            packet["tables"] = []
            packet["task_guidance"] = ("从给定原文比较同一指标或实验现象下的两项实际观测，逐项引用并说明差异和适用边界。用趋势或方向表达；仅有实验目的、设置或机制时跳过。"
                "如果原文给出数值，把答案句中的百分比、得分、耗时和数量改为有证据支持的方向或相对趋势。"
                "原文引文q逐字保留数字，数字禁令仅约束答案text。"
                "生成前检查答案text不含阿拉伯数字，避免复述数值型实验设置。"
                "最后说明该观察仅适用于哪些材料中明确的实验条件，或哪些场景仍需验证。")
    packet["packet_id"] = digest([packet["packet_id"], VERSION, packet.get("comparisons", []),
                                  packet.get("comparison_mode"), packet["evidence_ids"]])
    return packet


def prompt_material(packet):
    # Retain the native compact contract, but replace the old direct-read guidance.
    frame = compact_packets(pd.DataFrame([{"task_packet": packet}]))
    material = strict_json(frame.iloc[0]["slim_generation_input"])
    material["task_guidance"] = packet["task_guidance"]
    if packet.get("comparison_mode"):
        material["comparison_mode"] = packet["comparison_mode"]
    if packet.get("comparisons"):
        labels = {e["evidence_id"]: e["label"] for e in packet["evidence"]}
        material["comparisons"] = [{k: v for k, v in r.items() if k not in ("table_id", "chunk_id")}
                                   | {"e": labels[r["chunk_id"]]} for r in packet["comparisons"]]
        # Numeric coordinates remain in the recipes, so no full duplicate table JSON.
        material["tables"] = []
    return canonical(material)


_BOLD_MARKERS = re.compile(r"(?<!\*)\*\*([^*\n]+)\*\*(?!\*)")
_BOUNDARY = re.compile(
    r"边界|局限|仅|不能|不足|不代表|条件|无法(?:推断|确定|判断|证明|比较|推广|归因)|"
    r"未(?:能)?(?:提供|报告|验证|测试)|缺乏|限制|尚(?:不明确|待验证)|仍不明确|"
    r"(?:尚|仍)?需(?:要)?(?:进一步|额外|更多|另行)?(?:实验|研究)?验证|"
    r"\b(?:limits?|limitations?|only|cannot|insufficient|uncertain|not (?:reported|tested|established))\b",
    re.I,
)


def _quote_view(text):
    """Normalize formatting while retaining offsets into the original evidence."""
    markers = {i for m in _BOLD_MARKERS.finditer(text)
               for i in (m.start(), m.start() + 1, m.end() - 2, m.end() - 1)}
    parts, offsets = [], []
    for m in re.finditer(r"\s+|.[\u0300-\u036f]*", text, re.S):
        if m.start() in markers:
            continue
        # Compose accents and normalize fullwidth typography without flattening
        # meaning-bearing superscripts or subscripts.
        normalized = unicodedata.normalize("NFC", m.group())
        normalized = re.sub(r"[\uff01-\uff5e]", lambda char: chr(ord(char.group()) - 0xFEE0), normalized)
        for char in normalized:
            if char.isspace():
                if not parts or parts[-1] == " ":
                    continue
                char = " "
            parts.append(char)
            offsets.append(m.span())
    return "".join(parts), offsets


def restore_candidate_quotes(candidate, packet):
    """Restore only a unique, contiguous source span for a formatting variant."""
    evidence = {e["evidence_id"]: e["text"] for e in packet["evidence"]}
    views = {}
    for claim in candidate.get("claims", []):
        for support in claim["support"]:
            eid, quote = support["evidence_id"], support["quote"]
            source = evidence.get(eid, "")
            if not quote.strip() or quote in source:
                continue
            if eid not in views:
                views[eid] = _quote_view(source)
            view, offsets = views[eid]
            target = _quote_view(quote)[0].strip()
            if not target:
                continue
            start = view.find(target)
            if start < 0 or view.find(target, start + 1) >= 0:
                continue
            end = start + len(target) - 1
            left, right = offsets[start][0], offsets[end][1]
            original = source[left:right]
            # A match inside a compatibility character must cover its entire span.
            # Formatting delimiters at the span boundary may need to be included.
            for span in (original, source[max(0, left-2):right],
                         source[left:right+2], source[max(0, left-2):right+2]):
                if _quote_view(span)[0].strip() == target:
                    support["quote"] = span
                    break
    return candidate


_MAGNITUDE = r"\+?(?:\d+(?:\.\d+)?|\.\d+)"
_NUMBER_END = r"(?!\d|\.\d|,\d)"
_HIGHER = r"高(?:出|了)?|增加(?:了)?|上升(?:了)?|higher(?: by)?"
_LOWER = r"低(?:了)?|减少(?:了)?|降低(?:了)?|下降(?:了)?|lower(?: by)?"


def _operand_name(name):
    return re.escape(re.sub(r"\s*\[\d+\]$", "", name).strip())


def _directional_difference_span(output, recipe):
    """Match a positive magnitude only with both operands and an explicit direction."""
    delta = cell_number(recipe["difference"])
    if not delta:
        return None
    baseline = _operand_name(recipe["baseline"]["name"])
    comparison = _operand_name(recipe["comparison"]["name"])
    metric = recipe["metric"]
    time = bool(re.search(r"\b(?:sec(?:onds?)?|s)\b", metric, re.I))
    fps = bool(re.search(r"\bfps\b", metric, re.I))
    percent = recipe["operation"] == "percentage_points" or "%" in metric
    metres = bool(re.search(r"[（(]\s*m\s*[)）]", metric, re.I))
    if percent:
        suffix = r"\s*(?:(?:个)?百分点|pp(?![A-Za-z]))"
    elif time:
        suffix = r"\s*(?:秒|(?:s|sec(?:onds?)?)(?![A-Za-z]))"
    elif fps:
        suffix = r"\s*(?:FPS(?![A-Za-z])|帧/秒)"
    elif metres:
        suffix = r"\s*(?:米(?![/每²³])|m(?![A-Za-z0-9/²³]))"
    else:
        suffix = r"(?:\s*(?:个)?单位|(?=\s*(?:[，。；,;）)\n]|\[E\d+\]|$)))"
    # Restrict matches to the comparison clause so an unrelated number or
    # another comparison in the same answer cannot supply the magnitude.
    context = r"[^\d。！？；，;,!?\n]{0,48}?"
    metric_name = re.sub(r"[↑↓]", "", metric).strip()
    metric_pattern = re.escape(metric_name)
    if metres:
        context = r"(?:[^\d。！？；，;,!?\n]|(?<![A-Za-z0-9])L2(?![A-Za-z0-9])){0,48}?"
        if re.fullmatch(r"L2\s+(?:avg\.?|mean)\s*[（(]m[)）]", metric_name, re.I):
            metric_pattern += r"|(?<![A-Za-z0-9])L2\s*平均(?:距离)?误差"
    for subject, reference, sign in ((comparison, baseline, delta), (baseline, comparison, -delta)):
        direction = _HIGHER if sign > 0 else _LOWER
        if time:
            direction += r"|慢(?:了)?|slower(?: by)?" if sign > 0 else r"|快(?:了)?|faster(?: by)?"
        pattern = (rf"(?<![A-Za-z0-9_-]){subject}(?![A-Za-z0-9_-]){context}"
                   rf"(?:相比|相较于?|比|compared (?:to|with)|than)\s*"
                   rf"{reference}(?![A-Za-z0-9_-]){context}(?:{direction})\s*"
                   rf"(?P<value>{_MAGNITUDE}){_NUMBER_END}{suffix}")
        for match in re.finditer(pattern, output, re.I):
            if (cell_number(match["value"]) != abs(delta)
                    or re.search(r"不|未|没有|并非|\b(?:not|never)\b", match.group(), re.I)):
                continue
            if not (percent or time or fps) and not re.search(metric_pattern, match.group(), re.I):
                continue
            return match["value"]
    return None



def _recipe_value_in_answer(value, output):
    return bool(re.search(r"(?<![+\-\d.,])" + re.escape(value) + _NUMBER_END, output))


def _recover_comparison_recipe(packet, sentences, output):
    """Recover an omitted ID only when the cited pair and directed delta are unique."""
    cited = {ref["e"] for sentence in sentences for ref in sentence["support"]}
    labels = {e["evidence_id"]: e["label"] for e in packet["evidence"]}
    def reports_operand(operand):
        name = _operand_name(operand["name"])
        value = re.escape(operand["value"])
        return re.search(
            rf"(?<![A-Za-z0-9_-]){name}(?![A-Za-z0-9_-])[^，,。；;\n]{{0,48}}?"
            rf"(?:为|是|达到|得分|is|was|of|=)\s*{value}{_NUMBER_END}",
            output, re.I,
        )

    matches = [
        recipe for recipe in packet["comparisons"]
        if labels.get(recipe["chunk_id"]) in cited
        and all(reports_operand(recipe[k]) for k in ("baseline", "comparison"))
        and _directional_difference_span(output, recipe) is not None
    ]
    require(len(matches) == 1, "Missing comparison recipe ID without a unique cited pair")
    return matches[0]


def depth_errors(task, sentences, checks, mode="numeric", source=""):
    text = "\n".join(s["text"] for s in sentences)
    if task == "experiment_design":
        return ["Missing design section: " + label for label in DESIGN_SECTIONS
                if not re.search("【" + label + r"】\s*[^\n]{6,}", text)]
    if task == "result_analysis":
        errors = []
        if mode == "qualitative":
            if re.search(r"\d", numeric_answer_text(text, source)) or checks:
                errors.append("Qualitative result must not contain unverified numbers")
            if sum(bool(s.get("support")) for s in sentences if s.get("kind") in ("source_fact", "derived")) < 2:
                errors.append("Qualitative comparison needs two source-grounded observations")
            if not re.search(r"相比|相较|比较|更|优于|劣于|优越|差异|消融|超越|不如|逊于|强于|弱于|超过|对比|胜过|落后|compar|better|worse|higher|lower|outperform", text, re.I):
                errors.append("Qualitative result lacks comparison")
        elif not any(c["operation"] != "identity" for c in checks):
            errors.append("Result analysis requires a verified comparison")
        if len(sentences) < 3 or not _BOUNDARY.search(text):
            errors.append("Result analysis lacks interpretation or boundary")
        return errors
    return []


def expand_reply(raw, packet):
    """Expand V3 wire format to unchanged, independently verified source protocol."""
    from paper_dataflow.efficient_sft import expand_one
    if packet.get("quality_contract") != VERSION:
        return expand_one(raw, packet)
    data = strict_json(raw)
    jsonschema.validate(data, ACCEPT_SCHEMA)
    require(len(data["candidates"]) <= packet["requested"], "Too many candidates")
    require(len(data["candidates"]) == packet["requested"] or data["skip_reason"].strip(), "Missing skip reason")
    accepted, used = [], set()
    for i, original in enumerate(data["candidates"]):
        try:
            c = copy.deepcopy(original)
            c.setdefault("numeric_checks", [])
            if packet.get("comparisons"):
                key = c.pop("comparison_id", "")
                require(not c["numeric_checks"], "V3 recipe owns numeric checks")
                output = "\n".join(s["text"] for s in c["sentences"])
                if key:
                    recipe = next((r for r in packet["comparisons"] if r["comparison_id"] == key), None)
                    require(recipe is not None, "Unknown comparison recipe")
                else:
                    recipe = _recover_comparison_recipe(packet, c["sentences"], output)
                    key = recipe["comparison_id"]
                require(key not in used, "Duplicate comparison recipe")
                condition = recipe["condition"]
                refs = [{"table_id": recipe["table_id"], "row": recipe[k]["row"],
                         "column": recipe[k]["column"]} for k in ("baseline", "comparison")]
                checks = []
                for ref, name in zip(refs, ("baseline", "comparison")):
                    value = recipe[name]["value"]
                    checks.append({"operation": "identity", "operands": [ref], "result": value,
                        "answer_span": value, "unit": recipe["unit"],
                        "metric_direction": recipe["metric_direction"], "condition": condition})

                value = recipe["difference"]
                require(all(_recipe_value_in_answer(x["answer_span"], output) for x in checks),
                        "Recipe values missing from answer")
                if not _recipe_value_in_answer(value, output):
                    magnitude = _directional_difference_span(output, recipe)
                    require(magnitude is not None, "Recipe values missing from answer")
                    # The independent verifier calculates operand[1] - operand[0].
                    # Reverse the cells for a positive magnitude of a negative delta.
                    if cell_number(value) < 0:
                        refs.reverse()
                    value = magnitude
                checks.append({"operation": recipe["operation"], "operands": refs, "result": value,
                    "answer_span": value, "unit": recipe["difference_unit"],
                    "metric_direction": recipe["metric_direction"], "condition": condition})
                c["numeric_checks"] = checks
            else:
                c.pop("comparison_id", None)
            # Legacy expander is used for IDs and citation mapping, not for the
            # expanded sentence limit. Expand one sentence at a time and combine
            # its auditable claims without dropping or rewriting any text.
            parts = []
            for sentence in c["sentences"]:
                part = {"instruction": c["instruction"], "sentences": [sentence], "numeric_checks": []}
                expanded = strict_json(expand_one(canonical({"candidates": [part], "skip_reason": "single sentence"}), packet))
                part = expanded["candidates"][0]
                require("slim_invalid" not in part, part.get("slim_invalid", "Invalid sentence"))
                parts.append(part)
            result = {**parts[0], "local_id": str(i + 1),
                "output": "\n".join(p["output"] for p in parts),
                "claims": [claim for p in parts for claim in p["claims"]],
                "evidence_ids": list(dict.fromkeys(e for p in parts for e in p["evidence_ids"]))}
            # Convert non-recipe short table labels using the unchanged expander.
            if not packet.get("comparisons") and c["numeric_checks"]:
                mapping = {f"T{j}": t["table_id"] for j, t in enumerate(packet["tables"], 1)}
                for check in c["numeric_checks"]:
                    for operand in check["operands"]:
                        require(operand["table_id"] in mapping, "Unknown table label")
                        operand["table_id"] = mapping[operand["table_id"]]
            result["numeric_checks"] = c["numeric_checks"]
            used_evidence = set(result["evidence_ids"])
            source = "\n".join(e["text"] for e in packet["evidence"] if e["evidence_id"] in used_evidence)
            errors = depth_errors(packet["task_type"], c["sentences"], c["numeric_checks"],
                                  packet.get("comparison_mode", "numeric"), source)
            require(not errors, "; ".join(errors))
            accepted.append(restore_candidate_quotes(result, packet))
            if packet.get("comparisons"):
                used.add(key)
        except (ValueError, KeyError, TypeError) as exc:
            accepted.append({"local_id": str(i + 1), "slim_invalid": str(exc), "raw": original})
    return canonical({"candidates": accepted, "skipped_slots": [
        {"slot": str(i + 1), "reason": data["skip_reason"]} for i in range(len(accepted), packet["requested"])]})


def error_categories(errors):
    """Separate representational failures from arithmetic/semantic failures."""
    categories = set()
    for error in errors:
        if any(word in error for word in ("Ambiguous numeric cell", "out of range", "Unknown table", "Wrong operand count")):
            categories.add("TABLE_REPRESENTATION_OR_REFERENCE")
        elif any(word in error for word in ("Calculation differs", "Calculated result", "numbers absent")):
            categories.add("ANSWER_NUMERIC_MISMATCH")
        else:
            categories.add("METRIC_UNIT_OR_PROTOCOL")
    return sorted(categories)
