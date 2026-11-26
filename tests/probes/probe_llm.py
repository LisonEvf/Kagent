"""B7 探针：LLM 校验 TypeError（check_field_refs 传 dict）。

复现（AUDIT §8.1）：validate 的 input_fields 是 dict 列表，allowed_inputs 是字符串列表，
check_field_refs 对 dict 做 hash 抛 "unhashable type: 'dict'"。
"""
from kagent.llm.validation import validate


def main() -> None:
    try:
        validate(
            raw_response="{}",
            parsed_output={},
            schema_valid=True,
            input_fields=[{"step": 1}],
            allowed_inputs=["limit_up"],
            guess=None,
        )
        print("B7 OK（无 TypeError）")
    except TypeError as e:
        print("B7 未修复：", e)
        raise


if __name__ == "__main__":
    main()
