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
    "收款人|付款人|制单人|审核人|审批人|签发人|申请人姓名|户主|投保人|被保险人|受益人|员工姓名|职员"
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
    "LEGAL_CASE_ID": (r"[（(]\s*(?:19|20)\d{2}\s*[）)][\u4e00-\u9fa5A-Za-z0-9]{1,16}?号(?![\u4e00-\u9fa5])", 0, "rule"),
    "CASE_NUMBER": (r"[（(]\s*(?:19|20)\d{2}\s*[）)][\u4e00-\u9fa5A-Za-z0-9]{1,16}?号", 1, "rule"),
}

# 机构名称后缀（公司与机构、机关、医院、学校、银行网点）
ORG_SUFFIX = (
    "有限责任公司|股份有限公司|有限公司|集团有限公司|集团|合伙企业|个人独资企业|分公司|子公司|"
    "律师事务所|会计师事务所|税务师事务所|资产评估事务所|公证处|仲裁委员会|"
    "人民法院|人民检察院|人民法院[\u4e00-\u9fa5]{0,10}法庭|公安局|分局|派出所|司法局|司法局[\u4e00-\u9fa5]{0,6}局|"
    "市场监督管理局|财政局|税务局|教育局|民政局|人力资源和社会保障局|政府|管委会|委员会|"
    "医院|卫生院|社区卫生服务中心|诊所|门诊部|妇幼保健院|"
    "大学|学院|中学|小学|幼儿园|研究院|研究所|科学院|"
    "银行(?:[\u4e00-\u9fa5]{1,15})?(?:分行|支行|营业部|支行营业部)?"
)
ORG_REGEX = re.compile(
    rf"(?<![\u4e00-\u9fa5A-Za-z0-9])[\u4e00-\u9fa5（）()A-Za-z0-9]{{2,38}}?(?:{ORG_SUFFIX})(?![\u4e00-\u9fa5])"
)
# 上下文引导的机构：允许前面紧跟标签
ORG_CTX_REGEX = re.compile(
    rf"(?:单位名称|公司名称|企业名称|机构名称|开户名称|当事人名称)[:：\s]*([\u4e00-\u9fa5（）()A-Za-z0-9]{{2,38}}?(?:{ORG_SUFFIX}))"
)

CONTEXT_RULES: list[tuple[str, str, bool]] = [
    ("BIRTH_DATE", r"(?:出生日期|出生年月|出生于|生于)\s*[:：为是]?\s*((?:19|20)\d{2}\s*年\s*\d{1,2}\s*月(?:\s*\d{1,2}\s*[日号])?|(?:19|20)\d{2}[-/.]\d{1,2}[-/.]\d{1,2})", True),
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
            if e - s >= 6:
                spans.append((s, e, text[s:e]))
        for m in ORG_CTX_REGEX.finditer(text):
            s, e = _clean_span(text, m.start(1), m.end(1), m.start(1), m.end(1))
            if e - s >= 6:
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
            rf"(?:{ROLE_LABELS})\s*[:：]?\s*((?:{COMPOUND_SURNAMES})[\u4e00-\u9fa5]{{1,2}}|[{SURNAMES}][\u4e00-\u9fa5]{{1,2}})(?![\u4e00-\u9fa5])"
        )
        for m in role_pat.finditer(text):
            name = m.group(1)
            s, e = m.start(1), m.end(1)
            # 去掉末尾紧跟的称谓词（正则被汉字边界卡住时兜底）
            for suf in ("先", "女", "经", "法"):
                if name.endswith(suf) and len(name) == 3:
                    e -= 1
                    name = name[:-1]
                    break
            if name in NAME_STOPWORDS or len(name) < 2:
                continue
            # 对 3 字姓名若第 3 字为称谓首字（如“王伟先”后接“生”）裁剪
            if e < len(text) and text[e] in ("生", "士", "务") and len(name) == 3:
                if name[-1] in ("先", "女", "职"):
                    e -= 1
                    name = name[:-1]
            matches.append(MatchItem(s, e, "PERSON", text[s:e], "context"))

        # 独立称谓后缀：“张三先生”“李四女士”
        for m in re.finditer(rf"(?<![\u4e00-\u9fa5])([{SURNAMES}][\u4e00-\u9fa5]{{1,2}})(?:先生|女士)(?![\u4e00-\u9fa5])", text):
            s, e = m.start(1), m.end(1)
            val = text[s:e]
            if val not in NAME_STOPWORDS and not any(x in val for x in ("小", "老")):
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
            s, e = _clean_span(text, s, e, s, e)
            if e - s >= 8:
                matches.append(MatchItem(s, e, "ADDRESS", text[s:e], "rule"))

        addr_ctx = re.compile(r"(?:住所地|住址|户籍地址|联系地址|通讯地址|详细地址|家庭住址|注册地址|住所)[:：\s]*([^\n\r，。；;]{6,60}(?:号|室|楼|栋|单元|村|组|街|路|巷|道|弄))")
        for m in addr_ctx.finditer(text):
            s, e = _clean_span(text, m.start(), m.end(), m.start(1), m.end(1))
            if e > s:
                matches.append(MatchItem(s, e, "ADDRESS", text[s:e], "context"))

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
        if 2 <= len(stripped) <= 3 and stripped[0] in SURNAMES and stripped not in SHORT_NAME_EXCLUDE:
            s = text.find(stripped)
            matches.append(MatchItem(s, s + len(stripped), "PERSON", stripped, "context"))

    return matches
