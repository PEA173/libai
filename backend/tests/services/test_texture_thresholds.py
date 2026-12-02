"""质感守卫的阈值必须贴着真人语料分布，而不是它的 2-10 倍

为什么改（2026-09-26 用户实评「全是 ai 味，质量极差」）：
- 旧阈值：套话 warn 2.0 / fail 4.0，而真人正文 p99 只有 **0.44**、整批语料最大值 0.86；
  抽象词 warn 10.0 / fail 20.0，而真人 p99 只有 **3.91**；空洞总结句 warn 30%，
  而真人 p99 只有 **6%**。也就是说要超出真人分布 4-10 倍才肯报警。
- 结果：一批一眼假的设定文案被这套尺子打出 **100 分 / 全 pass**，
  而它自己的 evidence 里就写着"0.74/千字（真人 p99 为 0.44）"——数字都对，结论却是通过。
- 这不是"阈值太松"，这是假绿：违反本仓库红线「宁少不假绿」。

新口径：warn = 真人 p99（真人里最挤的 1% 才会被黄牌），fail = 真人整批最大值
（连最差的真人都没到这个数，就没有理由说它像人写的）。
"""
from app.services.guards import human_texture_quality as h


def test_套话警告线等于真人p99而不是它的四倍半():
    assert h.CLICHE_WARN == 0.44
    assert h.CLICHE_FAIL == 0.86, "判废线应压在真人语料最大值上"


def test_抽象词警告线等于真人p99():
    assert h.ABSTRACT_WARN == 3.91
    assert h.ABSTRACT_FAIL == 7.82, "判废线取 p99 的两倍"


def test_空洞总结句警告线等于真人p99():
    assert h.EMPTY_SUMMARY_WARN == 0.06


def test_实测那批ai味内容在新阈值下不再全绿():
    """0.74/千字套话 + 3.97/千字抽象词：旧尺子给 pass，新尺子必须至少黄牌"""
    assert 0.74 >= h.CLICHE_WARN, "这批内容的套话密度本该报警"
    assert 3.97 >= h.ABSTRACT_WARN, "这批内容的抽象词密度本该报警"


def test_警告线不得高于真人分布的p99():
    """防回退：以后有人想"给设定文案留余量"再往上调，这条会拦住"""
    assert h.CLICHE_WARN <= 0.44
    assert h.ABSTRACT_WARN <= 3.91
    assert h.EMPTY_SUMMARY_WARN <= 0.06
