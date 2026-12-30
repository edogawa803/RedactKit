from __future__ import annotations

import re

from .replacer import MatchItem

SURNAMES = (
    "王李张刘陈杨黄赵吴周徐孙马朱胡郭何高林罗郑梁谢宋唐许韩冯邓曹彭曾萧田董潘袁蔡蒋余于杜叶程苏魏吕丁任沈姚卢姜崔钟谭陆汪范金石廖贾夏韦付方白邹孟熊秦邱江尹薛闫段雷侯龙史陶黎贺顾毛郝龚邵万钱严覃武戴莫孔向汤"
    "常温康施文牛樊葛邢安齐易乔伍庞颜倪庄聂章鲁岳翟殷詹申欧耿关兰焦俞左柳甘祝包宁尚符舒阮柯纪梅童凌毕单季裴霍涂成苗谷盛曲翁冉骆蓝路游辛靳管柴蒙鲍华喻祁蒲房滕屈饶解牟艾尤阳时穆农司直古吉缪简车项连芦麦褚娄窦戚岑景党宫费卜冷晏席卫米柏宗瞿桂全佟应臧闵苟邬边卞姬师和仇栾隋商刁沙荣巫寇桑郎甄丛仲虞敖巩明佘池查麻苑迟邝"
)

# 角色标签后紧跟的中文姓名：2~4 字，排除常见职务/身份词
COMPOUND_SURNAMES = "欧阳|司马|上官|诸葛|皇甫|令狐|慕容|司徒|司空|长孙|宇文|东方|独孤|南宫"

ROLE_LABELS = (
    "当事人姓名|当事人|委托诉讼代理人|原告|被告|第三人|申请人|被申请人|委托人|受托人|诉讼代理人|委托代理人|代理人|法定代表人|法人代表|"
    "负责人|联系人|经办人|监护人|患者|患儿|姓名|卖方|买方|甲方|乙方|丙方|丁方|借款人|贷款人|出借人|保证人|担保人|"
    "抵押人|抵押人配偶|配偶|父亲|母亲|之子|之女|报案人|被害人|证人|鉴定人|记录人|审判员|审判长|书记员|律师|医师|医生|护士|"
    "收款人|付款人|制单人|审核人|审批人|签发人|申请人姓名|户主|投保人|被保险人|受益人|员工姓名|职员|"
    "调解员|仲裁员|书记员|审判长|审判员|承办法官|执行法官|执行员|签名人|拟稿人|核稿人"
)
TITLE_STOP = (
    "先生|女士|经理|主任|律师|法官|医生|教授|老师|总监|董事|同志|职务|电话|手机|身份证|住址|住所|地址|性别|年龄|民族|出生|"
    "因|与|于|在|和|及|诉|辩称|称|系|为|是|的|向|向贵院|贵院|本院|本案|一案"
)
NAME_STOPWORDS = {
    "同意", "委托", "代理", "申请", "负责", "证明", "身份", "号码", "人民", "法律", "合同", "协议", "公司", "有限",
    "患者", "姓名", "日期", "时间", "地址", "电话", "情况", "如下", "以上", "如果", "因为", "所以", "可以", "应当",
}

SHORT_NAME_EXCLUDE = NAME_STOPWORDS | {
    "王子", "王后", "王爷", "王朝", "王权", "王法", "王道", "王石",
    "马路", "马车", "马上", "马力", "马匹", "马甲", "马尾", "马虎",
    "方向", "方法", "方案", "方式", "方便", "方程", "方圆", "方针",
    "李白", "李杜",
    "高尚", "高山", "高楼", "高速", "高压", "高温", "高度", "高手",
    "林业", "林子", "林木", "林立",
    "周五", "周末", "周年", "周期", "周围", "周全",
    "金庸",
}

BUILTIN_REGEX: dict[str, tuple[str, int, str]] = {
    # type_id: (pattern, source_priority_group, flags_note)
    "ID_CARD": (r"(?<![0-9A-Za-z])[1-9]\d{5}(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx](?![0-9A-Za-z])", 0, "rule"),
    "PHONE": (r"(?<!\d)(?:\+?86[-\s]?)?(?:1[3-9]\d{9}|0\d{2,3}[-\s]\d{7,8}|0\d{9,10})(?!\d)", 0, "rule"),
    "EMAIL": (r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}(?![A-Za-z0-9.-])", 0, "rule"),
    "CREDIT_CODE": (r"(?<![A-Z0-9])[0-9A-HJ-NPQRTUWXY]{2}\d{6}[0-9A-HJ-NPQRTUWXY]{10}(?![A-Z0-9])", 0, "rule"),
    "BANK_CARD": (r"(?<![\d])\d{16,19}(?![\d])", 1, "rule"),
    "PASSPORT": (r"(?<![A-Za-z0-9])(?:[EeGg]\d{8}|[PpSsDd]\d{7})(?![A-Za-z0-9])", 0, "rule"),
    "AMOUNT": (r"(?:人民币|RMB|CNY|¥|￥)\s*\d{1,3}(?:,\d{3})*(?:\.\d{1,2})?(?:\s*[万亿]?\s*元?)?|\d{1,3}(?:,\d{3})+(?:\.\d{1,2})?\s*(?:元|万元|亿元)?|\d+(?:\.\d{1,2})?\s*(?:元|万元|亿元|美元|美金|港币)(?![\u4e00-\u9fa5])", 2, "rule"),
    "DATE": (r"(?:19|20)\d{2}\s*年\s*\d{1,2}\s*月(?:\s*\d{1,2}\s*[日号])?|(?:19|20)\d{2}[-/.]\d{1,2}[-/.]\d{1,2}(?!\d)", 3, "rule"),
    "TIME": (r"(?<!\d)(?:[01]?\d|2[0-3]):[0-5]\d(?::[0-5]\d)?(?!\d)", 3, "rule"),
    "IP_ADDRESS": (r"(?<!\d)(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)(?!\d)", 0, "rule"),
    "URL_WEBSITE": (r"https?://[^\s，。；、\"'<>）)】]+|www\.[A-Za-z0-9-]+\.[A-Za-z0-9.-]+[^\s，。；、\"'<>）)】]*", 0, "rule"),
    "LICENSE_PLATE": (r"[京津沪渝冀豫云辽黑湘皖鲁新苏浙赣鄂桂甘晋蒙陕吉闽贵粤青藏川宁琼使领][A-Z][·\-]?[A-Z0-9]{4,5}[A-Z0-9挂学警港澳]", 0, "rule"),
    "VIN": (r"(?<![A-Z0-9])[A-HJ-NPR-Z0-9]{17}(?![A-Z0-9])", 1, "rule"),
    "LEGAL_CASE_ID": (r"(?:[（(]\s*(?:19|20)\d{2}\s*[）)][\u4e00-\u9fa5A-Za-z0-9]{1,20}?号|[\u4e00-\u9fa5]{2,12}字第\s*\d{2,12}\s*号)", 0, "rule"),
    "CASE_NUMBER": (r"[（(]\s*(?:19|20)\d{2}\s*[）)][\u4e00-\u9fa5A-Za-z0-9]{1,20}?号", 1, "rule"),
}

# 机构名称后缀（公司与机构、机关、医院、学校、银行网点）
ORG_SUFFIX = (
    "有限责任公司|股份有限公司|有限公司|集团有限公司|集团有限公司|集团|合伙企业|个人独资企业|"
    "律师事务所|会计师事务所|税务师事务所|资产评估事务所|公证处|"
    "商事调解中心|商事调解院|人民调解委员会|仲裁委员会|"
    "人民法院|人民检察院|分局|支行|分行|营业部"
)
ORG_REGEX = re.compile(
    rf"(?<![\u4e00-\u9fa5A-Za-z0-9])[\u4e00-\u9fa5（）()A-Za-z0-9]{{2,34}}?(?:{ORG_SUFFIX})"
)
# 上下文引导的机构：允许前面紧跟标签
ORG_CTX_REGEX = re.compile(
    rf"(?:单位名称|公司名称|企业名称|机构名称|开户名称|当事人名称)[:：\s]*([\u4e00-\u9fa5（）()A-Za-z0-9]{{2,38}}?(?:{ORG_SUFFIX}))"
)

CONTEXT_RULES: list[tuple[str, str, bool]] = [
    ("BIRTH_DATE", r"(?:出生日期|出生年月|出生于|生于)\s*[:：为是]?\s*((?:19|20)\d{2}\s*年\s*\d{1,2}\s*月(?:\s*\d{1,2}\s*[日号])?|(?:19|20)\d{2}[-/.]\d{1,2}[-/.]\d{1,2})", True),
    ("BIRTH_DATE", r"(?<!\d)((?:19|20)\d{2}\s*年\s*\d{1,2}\s*月\s*\d{1,2}\s*日)\s*生(?![\u4e00-\u9fa5]{2}日)", True),
    # (type_id, regex_with_one_capture_group, strip_boundary_punct)
    ("AUTH_SECRET", r"(?:登录密码|支付密码|密码|口令|password|passwd|pwd)\s*[:：=为是]\s*([^\s，。；,;]{3,40})", True),
    ("USERNAME_PASSWORD", r"(?:登录账号|用户名|user\s*name|account)\s*[:：=]\s*([A-Za-z0-9_@.-]{3,40})", True),
    ("BANK_ACCOUNT", r"(?:银行账号|银行帐号|账号|帐号|账户号码)[:：\s]*(\d[\d\s-]{7,30}\d)", True),
    ("BANK_NAME", r"(?:开户银行|开户行|银行名称)[:：\s]*([^\s，。；;：:]{2,32})", True),
    ("POSTAL_CODE", r"(?:邮政编码|邮编)[:：\s]*(\d{6})(?!\d)", True),
    ("SOCIAL_SECURITY", r"(?:社保卡号?|社保编号|医保卡号)[:：\s]*([A-Za-z0-9]{8,20})", True),
    ("MED_RECORD_ID", r"(?:病历号|病案号|门诊号)[:：\s]*([A-Za-z0-9-]{3,25})", True),
    ("INPATIENT_NO", r"(?:住院号|住院编号)[:：\s]*([A-Za-z0-9-]{3,25})", True),
    ("REGISTRATION_NO", r"(?:登记号|挂号编号)[:：\s]*([A-Za-z0-9-]{3,25})", True),
    ("DOCUMENT_NUMBER", r"(?:文书编号|文件编号|文号)[:：\s]*([A-Za-z0-9（）()\[\]第\-—]{3,40})", True),
    ("CONTRACT_NO", r"(?:合同编号|合同号|协议编号)[:：\s]*([A-Za-z0-9\-—_/]{3,40})", True),
    ("FIN_TRANSACTION_ID", r"(?:交易流水号|流水号|交易单号)[:：\s]*([A-Za-z0-9]{8,40})", True),
    ("FIN_MERCHANT_ID", r"(?:商户号|商户编号)[:：\s]*([A-Za-z0-9]{6,30})", True),
    ("FIN_CUSTOMER_ID", r"(?:客户号|客户编号)[:：\s]*([A-Za-z0-9]{4,25})", True),
    ("DEVICE_ID", r"(?:IMEI|设备序列号|设备号|SN码)[:：\s]*([A-Za-z0-9]{10,20})", True),
    ("CERT_NO", r"(?:证件号码|证件编号)[:：\s]*([A-Za-z0-9]{6,22})", True),
    ("MED_DEPARTMENT", r"(?:科室|就诊科室|住院科室)[:：\s]*([\u4e00-\u9fa5]{2,10}(?:科|室|中心))", True),
]

ORG_REJECT_KEYWORDS = (
    "信用卡", "本金", "利息", "纠纷", "一案", "申请人", "被申请人", "要求", "偿还", "支付",
    "尚欠", "履行", "义务", "责任", "承担", "截至", "截止", "调解请求", "事实", "理由", "法律规定",
)
ORG_REQUIRED_SUFFIX_HINTS = ("公司", "集团", "事务所", "公证处", "调解中心", "调解院", "委员会", "仲裁委员会", "人民法院", "人民检察院", "银行", "分局", "支行", "分行")

TRAILING_NAME_VERBS = set("尚仅支按未应在于与的和及提承同已自因系为是任协向需将可还须仍也皆均所申请")

def _is_plausible_org(val: str) -> bool:
    if not val or len(val) < 5 or len(val) > 40:
        return False
    if any(k in val for k in ORG_REJECT_KEYWORDS):
        return False
    # 必须以明确机构后缀结尾（银行本身结尾仅允许“XX银行”而不带其他宾语）
    if "银行" in val:
        if not (val.endswith("银行") or val.endswith("分行") or val.endswith("支行") or val.endswith("营业部")):
            return False
    if not any(val.endswith(h) for h in ORG_REQUIRED_SUFFIX_HINTS):
        return False
    # 不允许内部出现角色分隔符后拼接其他实体（如“申请人”出现在非开头处）
    for role in ("申请人", "被申请人", "法定代表人", "联系人", "代理人"):
        if val.find(role) > 2:
            return False
    return True


def _trim_person_candidate(text: str, name: str, s: int, e: int) -> tuple[str, int]:
    for suf in ("先", "女", "经", "法"):
        if len(name) == 3 and name.endswith(suf):
            e -= 1
            name = name[:-1]
            break
    if len(name) == 3 and name[2] in TRAILING_NAME_VERBS:
        e -= 1
        name = name[:-1]
    return name, e


def _is_plausible_person(name: str) -> bool:
    if not name or not (2 <= len(name) <= 4):
        return False
    if name in NAME_STOPWORDS or name in SHORT_NAME_EXCLUDE:
        return False
    if any(k in name for k in ("银行", "人民", "公司", "信用", "纠纷", "法律", "调解", "合同", "申请", "身份", "地址", "电话", "本金", "利息", "律师", "事务所")):
        return False
    # 尾字为常见非姓名虚词时不取（含“律”：避免“王芳律师”被截取成“王芳律”）
    if name[-1] in ("的", "了", "与", "和", "向", "于", "在", "是", "为", "及", "或", "等", "号", "元", "年", "月", "律"):
        return False
    return True


LAWYER_ROLE_LABELS = (
    "委托诉讼代理人|诉讼代理人|委托代理人|代理律师|承办律师|辩护律师|专职律师|兼职律师|实习律师|律师"
)
PARTY_PERSON_LABELS = (
    "当事人姓名|当事人|委托人|委托方|受托人|受托方|原告|被告|第三人|申请人|被申请人|上诉人|被上诉人|"
    "申请执行人|被执行人|再审申请人|申诉人|反诉原告|反诉被告|甲方|乙方|丙方|丁方"
)
ORG_PROTECTED_TYPES = {"INSTITUTION_NAME", "ORG", "COMPANY_NAME", "GOVERNMENT_AGENCY", "WORK_UNIT"}
# 开启“全部名字保留”时统一保留的类型：自然人姓名 + 法人/单位/机构/银行名称
NAME_KEEP_TYPES = ORG_PROTECTED_TYPES | {"PERSON", "BANK_NAME"}


def _is_plausible_party_org(val: str) -> bool:
    if not val:
        return False
    if _is_plausible_org(val):
        return True
    # 银行简称直接作当事人抬头（如“申请人：华夏银行”）
    if 4 <= len(val) <= 12 and val.endswith("银行") and not any(k in val for k in ORG_REJECT_KEYWORDS):
        return True
    return False


def find_kept_party_orgs(text: str) -> set[str]:
    """识别委托人、受托人、当事人标签后的法人/机构名称（含银行简称），这些名称在法律文书中保留不脱敏。"""
    if not text:
        return set()
    orgs: set[str] = set()
    label_pat = re.compile(rf"(?:{PARTY_PERSON_LABELS})(?:\s*[（(][^）)\n]{{1,12}}[）)])?\s*[:：]\s*|(?:{PARTY_PERSON_LABELS})\s+")
    colon_pat = re.compile(rf"(?:{PARTY_PERSON_LABELS})(?:\s*[（(][^）)\n]{{1,12}}[）)])?\s*[:：]?\s*")
    for m in colon_pat.finditer(text):
        pos = m.end()
        # 无冒号且下一字符非空格直接连写的机构名也可识别；但避免把正文动词句误吞，仍走严格机构后缀校验
        seg = text[pos:pos + 60]
        if not seg:
            continue
        cand = None
        m_org = re.match(rf"[\u4e00-\u9fa5（）()A-Za-z0-9]{{2,38}}?(?:{ORG_SUFFIX})", seg)
        if m_org:
            cand = m_org.group(0)
            extra = re.match(r"(?:[\u4e00-\u9fa5]{1,8}(?:分行|支行|营业部))", seg[len(cand):len(cand) + 16])
            if extra and "银行" in cand:
                cand += extra.group(0)
        else:
            m_bank = re.match(r"[\u4e00-\u9fa5]{2,8}银行(?=[与，。、\s（(]|$)", seg)
            if m_bank:
                cand = m_bank.group(0)
        if cand and _is_plausible_party_org(cand):
            # 剥离开头可能紧贴的冒号残余
            cand = cand.lstrip("：:")
            if _is_plausible_party_org(cand):
                orgs.add(cand)
    return orgs


def find_lawyer_names(text: str) -> set[str]:
    """识别法律文书中应保留的姓名：代理律师 + 委托人/受托人/当事人（自然人）。保留历史函数名兼容调用。

    覆盖写法：
    1) 律师/委托人/受托人/当事人等角色标签后的姓名；
    2) 姓名紧跟“律师”二字：如“王芳律师”（排除“XX律师事务所”中的机构片段）；
    3) 姓名后带括号注明律师事务所身份：如“刘洋（XX律师事务所律师）”。
    """
    if not text:
        return set()
    names: set[str] = set()

    pat_label = re.compile(
        rf"(?:{LAWYER_ROLE_LABELS}|{PARTY_PERSON_LABELS})(?:\s*[（(][^）)\n]{{1,12}}[）)])?\s*[:：]?\s*((?:{COMPOUND_SURNAMES})[\u4e00-\u9fa5]{{1,2}}|[{SURNAMES}][\u4e00-\u9fa5]{{1,2}})"
    )
    for m in pat_label.finditer(text):
        s, e = m.start(1), m.end(1)
        name, e = _trim_person_candidate(text, m.group(1), s, e)
        name = text[s:e]
        if name.endswith("银") and text[e:e + 1] == "行":
            continue
        if not _is_plausible_person(name):
            continue
        if name.endswith(("事", "务", "业")) or name in ("事务所", "法律"):
            continue
        names.add(name)

    pat_suffix = re.compile(
        rf"((?:{COMPOUND_SURNAMES})[\u4e00-\u9fa5]{{1,2}}|[{SURNAMES}][\u4e00-\u9fa5]{{1,2}})(?=律师)"
    )
    for m in pat_suffix.finditer(text):
        cand = m.group(1)
        if cand[-1] in ("律", "的") or text[m.end():].startswith("事务所"):
            continue
        if _is_plausible_person(cand):
            names.add(cand)

    # 姓名后带括号注明律师事务所身份（如“刘洋（XX律师事务所律师）”）
    pat_firm = re.compile(
        rf"((?:{COMPOUND_SURNAMES})[\u4e00-\u9fa5]{{1,2}}|[{SURNAMES}][\u4e00-\u9fa5]{{1,2}})\s*[（(][^）)\n]{{0,40}}律师事务所[^）)\n]{{0,20}}[）)]"
    )
    for m in pat_firm.finditer(text):
        cand = m.group(1)
        if cand[-1] != "律" and _is_plausible_person(cand):
            names.add(cand)
    return names


def filter_protected_person_matches(matches: list, protected: set[str], protected_orgs: set[str] | None = None) -> list:
    if not protected and not protected_orgs:
        return matches
    return [
        m for m in matches
        if not (m.type_id == "PERSON" and m.text in protected)
        and not (protected_orgs and m.type_id in ORG_PROTECTED_TYPES and m.text in protected_orgs)
    ]


TRIM_LEFT = "：:，,。；;、（）()【】[]「」《》<> \t\r\n　"
TRIM_RIGHT = "：:，,。；;、（）()【】[]「」《》<> \t\r\n　"


def _clean_span(text: str, start: int, end: int, group_start: int, group_end: int) -> tuple[int, int]:
    s = group_start
    e = group_end
    while s < e and text[s] in TRIM_LEFT:
        s += 1
    while e > s and text[e - 1] in TRIM_RIGHT:
        e -= 1
    return s, e


def run_builtin_rules(text: str, enabled_types: set[str]) -> list[MatchItem]:
    matches: list[MatchItem] = []

    for type_id, (pattern, _, _) in BUILTIN_REGEX.items():
        if type_id not in enabled_types:
            continue
        try:
            for m in re.finditer(pattern, text):
                s, e = m.span()
                # 银行卡 16~19 位纯数字若与身份证 18 位重叠，由去重优先级处理
                val = text[s:e]
                if type_id in ("BANK_CARD", "VIN") and len(val) < 16:
                    continue
                matches.append(MatchItem(s, e, type_id, val, "rule"))
        except re.error:
            continue

    # 身份证同时命中的 16~19 位数字串跳过（BANK_CARD 与 ID_CARD 区间重叠时由 replacer 优先长度/顺序处理）
    if "BANK_CARD" in enabled_types and "ID_CARD" in enabled_types:
        id_spans = [(m.start, m.end) for m in matches if m.type_id == "ID_CARD"]
        matches = [
            m for m in matches
            if not (m.type_id == "BANK_CARD" and any(a <= m.start and m.end <= b for a, b in id_spans))
        ]

    # 机构/公司/单位
    org_types = {"INSTITUTION_NAME", "ORG", "COMPANY_NAME", "GOVERNMENT_AGENCY", "WORK_UNIT"} & enabled_types
    if org_types:
        primary = "INSTITUTION_NAME" if "INSTITUTION_NAME" in org_types else (
            "COMPANY_NAME" if "COMPANY_NAME" in org_types else sorted(org_types)[0]
        )
        spans = []
        for m in ORG_REGEX.finditer(text):
            s, e = _clean_span(text, m.start(), m.end(), m.start(), m.end())
            # 剥离常见前缀标签如“原告”紧贴机构的情况（正则已限制非汉字开头，但标签是汉字需处理）
            seg = text[s:e]
            for label in ("原告", "被告", "第三人", "申请人", "被申请人", "买方", "卖方", "甲方", "乙方", "丙方"):
                if seg.startswith(label) and len(seg) > len(label) + 6:
                    idx = s + len(label)
                    if text[idx:idx + 1] in ("：", ":"):
                        idx += 1
                    s = idx
                    break
            val_raw = text[s:e]
            # 银行带分支后缀补全：例如匹配停在“有限公司”但后面紧跟“重庆分行/支行”
            extra = re.match(r"(?:[一-龥]{1,8}(?:分行|支行|营业部))", text[e:e+16])
            if extra and ("银行" in val_raw):
                e += len(extra.group(0))
                val_raw = text[s:e]
            if _is_plausible_org(val_raw):
                spans.append((s, e, val_raw))
        for m in ORG_CTX_REGEX.finditer(text):
            s, e = _clean_span(text, m.start(1), m.end(1), m.start(1), m.end(1))
            if _is_plausible_org(text[s:e]):
                spans.append((s, e, text[s:e]))
        for s, e, val in spans:
            for t in org_types:
                matches.append(MatchItem(s, e, t, val, "rule"))
            # 仅保留一个主标签即可满足勾选类别（避免同段文本重复叠加不同机构标签导致去重随机）
            # 具体类型分配：含“银行”用 INSTITUTION_NAME，含“公司/集团”优先 COMPANY_NAME 若勾选
            chosen = primary
            if "COMPANY_NAME" in org_types and ("公司" in val or "集团" in val):
                chosen = "COMPANY_NAME"
            elif "GOVERNMENT_AGENCY" in org_types and any(k in val for k in ("法院", "检察", "公安", "政府", "局", "委员会")):
                chosen = "GOVERNMENT_AGENCY"
            elif "WORK_UNIT" in org_types and "INSTITUTION_NAME" not in enabled_types and "COMPANY_NAME" not in enabled_types:
                chosen = "WORK_UNIT"
            matches = [m for m in matches if not (m.start == s and m.end == e and m.type_id in org_types)]
            matches.append(MatchItem(s, e, chosen, val, "rule"))

    # 上下文取值规则（标签留在框外）
    for type_id, pattern, _ in CONTEXT_RULES:
        if type_id not in enabled_types:
            continue
        for m in re.finditer(pattern, text, flags=re.IGNORECASE):
            s, e = _clean_span(text, m.start(), m.end(), m.start(1), m.end(1))
            if e > s:
                matches.append(MatchItem(s, e, type_id, text[s:e], "context"))

    # 中文姓名：角色上下文 + 姓氏库
    if "PERSON" in enabled_types:
        role_pat = re.compile(
            rf"(?:{ROLE_LABELS})(?:\s*[（(][^）)\n]{{1,12}}[）)])?\s*[:：]?\s*((?:{COMPOUND_SURNAMES})[一-龥]{{1,2}}|[{SURNAMES}][一-龥]{{1,2}})"
        )
        for m in role_pat.finditer(text):
            name = m.group(1)
            s, e = m.start(1), m.end(1)
            name, e = _trim_person_candidate(text, name, s, e)
            if name.endswith("银") and text[e:e+1] == "行":
                continue
            if not name or not _is_plausible_person(name):
                continue
            matches.append(MatchItem(s, e, "PERSON", text[s:e], "context"))

        # 独立称谓后缀：“张三先生”“李四女士”
        for m in re.finditer(rf"(?<![\u4e00-\u9fa5])([{SURNAMES}][\u4e00-\u9fa5]{{1,2}})(?:先生|女士)(?![\u4e00-\u9fa5])", text):
            s, e = m.start(1), m.end(1)
            val = text[s:e]
            if _is_plausible_person(val) and not any(x in val for x in ("小", "老")):
                # “老王/老张”类不取，“王小明”可
                matches.append(MatchItem(s, e, "PERSON", val, "context"))

    # 地址：省市区街道门牌链或地址标签引导
    if "ADDRESS" in enabled_types:
        addr_pat = re.compile(
            r"(?:[\u4e00-\u9fa5]{2,8}(?:省|自治区|市))?[\u4e00-\u9fa5]{1,10}(?:市|区|县|州|旗|盟)"
            r"[\u4e00-\u9fa5]{0,15}?(?:街道|镇|乡|路|街|大道|大街|巷|胡同|弄)"
            r"[\u4e00-\u9fa5A-Za-z0-9\-—号弄栋楼座单元室层院]{0,24}"
        )
        for m in addr_pat.finditer(text):
            s, e = m.span()
            if "路" not in text[s:e] and "街" not in text[s:e] and "道" not in text[s:e] and "镇" not in text[s:e] and "巷" not in text[s:e]:
                continue
            seg = text[s:e]
            for label in ("家庭住址", "户籍地址", "联系地址", "通讯地址", "详细地址", "注册地址", "住所地", "住址", "地址"):
                if seg.startswith(label):
                    s += len(label)
                    break
            else:
                if seg.startswith("住") and len(seg) >= 8:
                    s += 1
            s, e = _clean_span(text, s, e, s, e)
            if e - s >= 8:
                matches.append(MatchItem(s, e, "ADDRESS", text[s:e], "rule"))

        addr_ctx = re.compile(r"(?<![\u4e00-\u9fa5])(?:住所地|住址|户籍地址|联系地址|通讯地址|详细地址|家庭住址|注册地址|住所|地址|住)[:：\s]*([^\n\r，。；;]{6,90})")
        for m in addr_ctx.finditer(text):
            s, e = _clean_span(text, m.start(), m.end(), m.start(1), m.end(1))
            while e > s and text[e - 1] in "、及和":
                e -= 1
            seg = text[s:e]
            if e - s >= 6 and any(k in seg for k in ("号", "路", "街", "镇", "村", "区", "县", "楼", "层", "室")):
                matches.append(MatchItem(s, e, "ADDRESS", seg, "context"))

    # 性别、年龄（保守：仅标签引导）
    if "GENDER" in enabled_types:
        for m in re.finditer(r"(?:性别)\s*[:：]?\s*(男|女)(?![\u4e00-\u9fa5])", text):
            matches.append(MatchItem(m.start(1), m.end(1), "GENDER", m.group(1), "context"))
    if "AGE" in enabled_types:
        for m in re.finditer(r"(?:年龄)\s*[:：]?\s*(\d{1,3}\s*岁)(?![\u4e00-\u9fa5])", text):
            matches.append(MatchItem(m.start(1), m.end(1), "AGE", m.group(1), "context"))
    if "NATIONALITY" in enabled_types:
        for m in re.finditer(r"(?:国籍)[:：\s]*([\u4e00-\u9fa5]{2,8}(?:国|籍|地区)?)", text):
            matches.append(MatchItem(m.start(1), m.end(1), "NATIONALITY", m.group(1), "context"))
    if "ETHNICITY" in enabled_types:
        for m in re.finditer(r"(?:民族)[:：\s]*([\u4e00-\u9fa5]{2,8}族)", text):
            matches.append(MatchItem(m.start(1), m.end(1), "ETHNICITY", m.group(1), "context"))
    if "POLITICAL" in enabled_types:
        for m in re.finditer(r"(?:政治面貌)[:：\s]*(中共党员|共青团员|民主党派|群众)", text):
            matches.append(MatchItem(m.start(1), m.end(1), "POLITICAL", m.group(1), "context"))

    # 整段文本本身即为短姓名（如表格名单单元格中的“张伟”）
    if "PERSON" in enabled_types and not any(m.type_id == "PERSON" for m in matches):
        stripped = text.strip(" ：:，,。；;、\t\r\n　")
        if 2 <= len(stripped) <= 3 and stripped[0] in SURNAMES and _is_plausible_person(stripped):
            s = text.find(stripped)
            matches.append(MatchItem(s, s + len(stripped), "PERSON", stripped, "context"))

    matches = filter_protected_person_matches(matches, find_lawyer_names(text), find_kept_party_orgs(text))

    return matches
