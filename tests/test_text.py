from conftest import GOOD

from meis.text import jaccard, lint_skill, parse_frontmatter, tokens


def test_tokens_chinese_bigrams_and_latin():
    toks = tokens("用户常用编辑器是 vim")
    assert "用户" in toks and "编辑" in toks and "vim" in toks


def test_tokens_single_cjk():
    assert tokens("猫") == ["猫"]


def test_jaccard():
    assert jaccard(["a", "b"], ["a", "b"]) == 1.0
    assert jaccard([], ["a"]) == 0.0


def test_frontmatter_block_scalar_and_nested():
    fm, body = parse_frontmatter(GOOD.format(name="alpha"))
    assert fm["name"] == "alpha"
    assert fm["metadata"]["version"] == "1.0.0"
    assert "## 测试" in body


def test_frontmatter_crlf_and_bom():
    text = GOOD.format(name="alpha")
    assert lint_skill(text.replace("\n", "\r\n"), "alpha")[0] == []
    assert lint_skill("\ufeff" + text, "alpha")[0] == []


def test_lint_missing_sections():
    text = "---\nname: alpha\ndescription: 当用户需要 alpha 时使用，按步骤完成检查\n---\n# A\n"
    errors, _ = lint_skill(text, "alpha")
    assert any("测试" in e for e in errors) and any("来源" in e for e in errors)


def test_lint_bad_name_and_mismatch():
    assert lint_skill(GOOD.format(name="Alpha_X"), "alpha")[0]
    assert lint_skill(GOOD.format(name="beta"), "alpha")[0]
    assert lint_skill(GOOD.format(name="-alpha"), "-alpha")[0]
    assert lint_skill(GOOD.format(name="al--pha"), "al--pha")[0]


def test_lint_no_frontmatter():
    errors, _ = lint_skill("# just markdown", "alpha")
    assert errors
