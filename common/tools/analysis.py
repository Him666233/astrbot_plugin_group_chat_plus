"""AI1 仅能设置候选的绝对分数和建议。一个批次严格按模型给出的顺序生效。"""

from ..platform.llm_client import function


def schemas(highest):
    number = {"type": "integer", "minimum": 1, "maximum": highest, "description": "本轮候选号"}
    return (
        function(
            "adjust_weight",
            "设置一条候选的最终分数，可重复修订，后一次覆盖前一次。",
            {
                "message_no": number,
                "weight": {"type": "integer", "minimum": 0, "maximum": 100},
            },
        ),
        function(
            "set_advice",
            "向 AI2 提交建议中心和简短建议，可多次修订。",
            {
                "message_no": number,
                "suggestion": {"type": "string", "minLength": 1, "maxLength": 2000},
            },
        ),
    )


def apply(call, advice):
    """无效调用只返回错误，不覆盖已经生效的合法值。"""

    args = call.args
    number = args.get("message_no")
    if type(number) is not int or number not in advice.scores:
        return {"错误": "候选号无效，请从本轮选择。"}
    if call.name == "adjust_weight" and set(args) == {"message_no", "weight"}:
        score = args["weight"]
        if type(score) is int and 0 <= score <= 100:
            advice.scores[number] = score
            return {"已更新": number, "当前分数": score}
    if call.name == "set_advice" and set(args) == {"message_no", "suggestion"}:
        note = args["suggestion"]
        if type(note) is str and note.strip() and len(note) <= 2000:
            advice.focus, advice.suggestion = number, note.strip()
            return {"已更新建议": number}
    return {"错误": "只允许合法的调权或建议工具参数。"}
