"""动作定义：code 稳定入库，name 只做展示，改名不影响历史数据。

每个动作除了剂量，还带四块专业信息：
  why     —— 针对什么失衡、为什么放在办公室场景
  cues    —— 三个自检点（判别"做对了没有"，比错误清单更好用）
  breath  —— 呼吸怎么配，这一项最容易出事（憋气升血压）
  watch   —— 什么信号必须停
"""
from dataclasses import dataclass

# kind: SR=组数+次数  R=次数  S=秒数
SR, R, S = "SR", "R", "S"


@dataclass(frozen=True)
class Exercise:
    code: str
    name: str
    metric: str            # 对应报表哪一列；other = 只记录不汇总
    kind: str
    default_sets: int = 0
    default_reps: int = 0
    default_secs: int = 0
    muscle: str = ""
    dose: str = ""
    key: str = ""
    mistakes: str = ""
    easier: str = ""
    harder: str = ""
    stealth: str = ""
    why: str = ""
    cues: tuple = ()
    breath: str = ""
    watch: str = ""


EXERCISES = [
    Exercise("squat", "椅子深蹲", "squat", SR, 3, 10, 0,
             muscle="臀大肌、股四头肌",
             dose="3 组 × 10 次，组间 45 秒",
             key="站到椅前约半步，髋部先后坐，轻触椅面即起身；下蹲 2 秒、起身 1 秒。",
             mistakes="弯腰代偿、膝盖内扣、起身时把膝关节锁死",
             easier="手扶桌沿减负荷", harder="单腿箱式深蹲", stealth="中",
             why="久坐最先「关机」的是臀大肌。这个动作练的是髋铰链——把「弯腰拿东西」和「蹲下去」重新分开，这是久坐后最容易被混淆的一组模式。",
             cues=("髋先向后，膝跟着屈，像身后有把椅子",
                   "膝盖方向与第二脚趾一致，不内扣",
                   "起身时脚掌三点压地，臀部主动收紧"),
             breath="下蹲吸气、起身呼气，全程不憋气。",
             watch="膝盖弹响且伴疼痛、或下蹲时腰先弯——说明髋活动度不足，先降幅度别硬蹲。"),

    Exercise("wall_sit", "靠墙静蹲", "wall_sit", S, 0, 0, 40,
             muscle="股四头肌、臀大肌",
             dose="40–60 秒 × 3 组",
             key="背贴墙下滑至膝角约 100–120°，重心压全脚掌；用力时持续呼吸。",
             mistakes="膝角过小（蹲太深）、塌腰、憋气导致血压升高",
             easier="角度调浅至 120–140°", harder="单腿静蹲", stealth="中",
             why="低位移的等长收缩，能提高股四头肌耐力又不弄皱衣服。膝周无力带来的上下楼不适，用它最直接。",
             cues=("后脑、上背、臀三点贴墙",
                   "膝角 100–120°，不要蹲到 90° 以下",
                   "重心压全脚掌，脚趾不抓地"),
             breath="开口呼吸或低声数数，绝对不憋气——憋气会让血压瞬间飙升。",
             watch="高血压者控制在 20–30 秒；膝前侧出现刺痛立即起立。"),

    Exercise("core_brace", "坐姿腹部支撑", "core", S, 0, 0, 10,
             muscle="腹横肌、深层核心",
             dose="5 组 × 10 秒",
             key="坐直，吸气让肋骨向两侧与后背扩张；呼气时像系紧腰带一样轻收腹。",
             mistakes="吸肚子、憋气、塌腰后靠",
             easier="保持时间减到 5 秒", harder="加单腿抬起保持", stealth="高",
             why="久坐让腹横肌「忘记」提前收缩，腰椎只好被动扛住整个上身。这里练的是张力，不是卷腹——卷腹练的是屈曲，久坐的人不缺屈曲。",
             cues=("呼气末腹壁四面同时收紧，腰侧也要有张力",
                   "不是把肚子吸进去，而是像系紧一条腰带",
                   "保持时胸廓仍能正常起伏"),
             breath="先呼气建立张力，再在张力下做浅呼吸，不是憋住不动。",
             watch="憋到脸红、头晕说明张力过大，降到三成力度重做。"),

    Exercise("desk_plank", "桌沿斜板", "other", S, 0, 0, 20,
             muscle="腹直肌、抗伸展链",
             dose="2 组 × 20 秒",
             key="双手撑桌沿，身体前倾成一条斜线，收腹夹臀，肩胛稳定不塌陷。",
             mistakes="塌腰翘臀、抬头看屏幕、肩胛塌在关节上",
             easier="站直一些降低角度", harder="脚后移、降低支撑高度", stealth="中",
             why="抗伸展训练用桌面替代地面，不用趴地上也不脏衣服；角度越高越省力，是少数能按「办公桌高度」调难度的动作。",
             cues=("头、背、臀一条线，臀不翘也不塌",
                   "肩胛下沉，别把重量挂在肩关节上",
                   "收腹时同时夹臀，腰才不会被拉长"),
             breath="正常呼吸，不屏气；撑不住的信号是腰先塌，不是手臂先酸。",
             watch="手腕不适可改为握拳撑，别硬顶。"),

    Exercise("scap_retract", "肩胛后缩", "scap", R, 0, 20, 0,
             muscle="中下斜方肌、菱形肌",
             dose="2 组 × 10 次，每次保持 3 秒",
             key="先把肩胛骨向下沉，再向后靠拢，胸口不刻意挺起；放松时缓慢回到中立位。",
             mistakes="耸肩发力、把背夹成一条缝、弹震式回弹",
             easier="幅度减半，只做意念收缩", harder="加弹力带划船", stealth="高",
             why="圆肩的本质是中下斜方肌耐力不足，而不是「背太紧」。这个动作练的是把肩胛骨按回原位并保持住的能力。",
             cues=("顺序是「先沉、再收」，反了就是耸肩",
                   "胸口不挺、肋骨不外翻",
                   "保持 3 秒，放松时用 3 秒慢回"),
             breath="后缩时呼气，回位时吸气。",
             watch="做完觉得脖子更累，说明是上斜方肌在代偿，把幅度减半重来。"),

    Exercise("calf_raise", "站姿提踵", "calf", R, 0, 30, 0,
             muscle="小腿三头肌、静脉泵",
             dose="30 次 × 2 组",
             key="踮到最高停 1 秒，再缓慢落到底；全程慢速不弹震。",
             mistakes="速度过快、幅度不全、靠惯性弹",
             easier="坐姿提踵", harder="单腿提踵", stealth="极高",
             why="小腿被称作「第二心脏」，收缩时把静脉血往上挤。久坐引起的脚踝发胀、下肢沉重，这个是见效最快的。",
             cues=("踮到最高处停 1 秒，感受小腿收紧",
                   "落到底再起，不做半程",
                   "重心压在前脚掌内侧，不外翻"),
             breath="自然呼吸，30 次里不要憋气。",
             watch="跟腱位置疼痛就减小幅度；有静脉曲张先做踝泵。"),

    Exercise("wall_angel", "靠墙天使", "other", R, 0, 8, 0,
             muscle="胸椎伸展、肩外旋肌群",
             dose="2 组 × 8 次",
             key="背贴墙，后脑、上背、臀贴墙；手臂呈 W 位沿墙上下滑动，腰不离墙。",
             mistakes="腰椎顶墙代偿、耸肩、硬顶到疼痛",
             easier="只做手臂滑动不抬肘", harder="站得更近墙", stealth="低",
             why="圆肩真正的限制常在胸椎——胸椎不能后伸，肩再练也回不去。这个动作是把胸椎「解锁」，所以它比单纯拉伸胸肌更治本。",
             cues=("后脑、上背、臀贴墙，腰下留一掌缝",
                   "手臂 W 位沿墙滑，肘尽量不离墙",
                   "滑到肩前有牵拉就停，不硬顶"),
             breath="上滑吸气、下滑呼气，别屏气硬推。",
             watch="腰拱起来顶墙就是代偿，缩小幅度；肩前侧刺痛立即停。"),

    Exercise("chin_tuck", "下巴内收", "other", R, 0, 10, 0,
             muscle="深层颈屈肌",
             dose="2 组 × 10 次，每次保持 5 秒",
             key="下巴水平微收做出双下巴，后脑向上顶；眼睛保持平视。",
             mistakes="低头代替后缩、用力过猛、肩膀跟着抬",
             easier="靠椅背做，减少负荷", harder="加弹力带抗阻", stealth="高",
             why="头前伸时深层颈屈肌被拉长失能，表层肌肉只好一直绷着——这就是「脖子酸但按不松」的原因。收下巴是把它重新叫醒。",
             cues=("下巴水平往后，不是往下",
                   "后脑向上顶，像被一根线提着",
                   "眼睛平视，肩膀不动"),
             breath="保持 5 秒期间正常呼吸。",
             watch="出现手麻、头晕、视物模糊立即停止并就医评估。"),

    Exercise("hip_abduct", "扶椅髋外展", "other", R, 0, 15, 0,
             muscle="臀中肌",
             dose="2 组 × 15 次/侧",
             key="手扶椅背，单腿向侧方抬起，骨盆保持水平不歪，脚尖朝前。",
             mistakes="身体侧倾代偿、抬腿过高、脚尖外旋",
             easier="减小幅度贴地滑", harder="加弹力圈", stealth="中",
             why="臀中肌负责骨盆稳定。它无力时走路膝内扣、久站腰酸，而深蹲练不到它——必须单独做侧向动作。",
             cues=("骨盆保持水平，不跟着腿歪",
                   "脚尖朝前，不外旋",
                   "抬到约 30° 就够，高度不等于效果"),
             breath="抬起呼气，落下吸气。",
             watch="腰侧代偿性侧弯说明幅度过大，降一半重做。"),

    Exercise("clam_seated", "坐姿蚌式", "other", R, 0, 15, 0,
             muscle="臀中肌、臀小肌",
             dose="15 次 × 2 组",
             key="坐椅前 1/3，脚掌相对、膝盖分开；有弹力圈套在膝上，没有就用双手向外顶膝做对抗，缓慢开合。",
             mistakes="腰塌下去代偿、靠手猛推、速度过快收不住",
             easier="去掉对抗，只做开合", harder="加弹力圈，或顶端停 2 秒", stealth="高",
             why="臀中肌在久坐时几乎不参与工作，它无力会让走路膝内扣、久站腰酸。侧卧蚌式得躺下，坐姿版在工位就能做，阻力靠弹力圈或双手。",
             cues=("坐骨坐稳，腰不塌下去",
                   "膝盖开到最大停 1 秒再合",
                   "全程脚掌贴在一起，不分开"),
             breath="打开时呼气，合拢时吸气。",
             watch="膝关节外侧弹响并伴疼痛，说明幅度过大或膝在扭转，缩小幅度重做。"),

    Exercise("stand_hip_ext", "站姿髋伸展", "other", R, 0, 15, 0,
             muscle="臀大肌、腘绳肌",
             dose="15 次 × 2 组/侧",
             key="手扶椅背，单腿伸直向后伸髋，骨盆保持水平不转，顶端夹臀停 1 秒再缓慢回落。",
             mistakes="塌腰代偿、骨盆跟着转、靠甩腿借力",
             easier="屈膝小幅后摆", harder="顶端停 2 秒，或加踝部负重", stealth="中",
             why="臀桥要躺下，站姿髋伸展练的是同一块臀大肌。久坐让臀大肌「失忆」，这是把髋的伸展模式重新教会的最省事版本。",
             cues=("骨盆不跟着转，肩膀不歪",
                   "顶端是夹臀，不是把腿抬高",
                   "回落要慢，别让腿自己掉下来"),
             breath="后伸时呼气，回落时吸气。",
             watch="腰骶部出现刺痛说明在塌腰代偿，不是练到位，减小幅度。"),

    Exercise("hip_stretch", "站姿髋屈肌拉伸", "other", S, 0, 0, 30,
             muscle="髂腰肌、股直肌",
             dose="30 秒 × 2 组/侧",
             key="前后分腿，收腹夹臀让骨盆后倾，再把重心前移。",
             mistakes="塌腰前推、拉伸到腰痛、屏气",
             easier="改为坐姿单腿拉伸", harder="弓步加深、抬后腿", stealth="中",
             why="久坐让髂腰肌短缩，把骨盆往前拽成前倾——这是「明明不胖但小腹凸」和久坐腰酸的常见来源。",
             cues=("先收腹夹臀，让骨盆后倾再前移重心",
                   "牵拉感在大腿根前侧，不在腰",
                   "后腿膝微屈，别锁死"),
             breath="长呼气时加深幅度，不屏气硬压。",
             watch="拉到大腿前侧发麻或串痛（神经症状）立即停，别继续压。"),

    Exercise("chest_stretch", "门框胸大肌拉伸", "other", S, 0, 0, 30,
             muscle="胸大肌、胸小肌",
             dose="30 秒 × 2 组/侧",
             key="前臂贴门框，肘略低于肩，身体缓慢前倾至胸前有牵拉感。",
             mistakes="耸肩、弹震式拉伸、手抬太高变成肩关节挤压",
             easier="单手做，减小幅度", harder="加大前倾、抬肘", stealth="中",
             why="胸小肌短缩会把肩胛骨拉向前下方，圆肩就固定住了。拉伸要拉在「胸前」，拉在「肩前」就变成关节挤压了。",
             cues=("肘略低于肩，不要抬到肩以上",
                   "身体前倾，肩膀保持下沉",
                   "牵拉感在胸前，不在肩关节前侧"),
             breath="长呼气时前倾加深，不憋气。",
             watch="肩前侧出现刺痛（撞击感）就降低手臂高度或改单手。"),

    Exercise("fig4_seated", "坐姿 4 字拉伸", "other", S, 0, 0, 30,
             muscle="臀中肌、梨状肌",
             dose="30 秒 × 2 组/侧",
             key="坐椅前 1/3，一脚踝搭在对侧膝上（小腿摆成 4 字），背挺直，从髋部向前倾，直到臀部深层有牵拉感。",
             mistakes="弓背去够脚（变成拉腰）、往下压膝盖、弹震式前压",
             easier="手撑大腿，只做轻微前倾",
             harder="前倾加深，并用同侧手轻压膝盖", stealth="高",
             why="久坐让梨状肌与臀中肌持续短缩，牵拉感会串到大腿后侧，常被误当成坐骨神经痛。4 字是坐着就能做、最接近梨状肌拉伸的一个。",
             cues=("先把背挺直，再从髋部前倾，不是弓背",
                   "牵拉感在臀部深层或大腿根后侧，不是腰",
                   "脚踝搭膝就好，不要往下压膝盖"),
             breath="呼气时前倾加深，吸气回一点。",
             watch="出现从臀部往小腿的放电样串痛（和牵拉感不同）立即停，那是神经症状。"),

    Exercise("upper_trap_stretch", "上斜方肌拉伸", "other", S, 0, 0, 30,
             muscle="上斜方肌、颈侧筋膜",
             dose="30 秒 × 2 组/侧",
             key="坐直，同侧手抓椅边把肩固定住，另一只手把头轻压向对侧，耳朵靠向肩膀；靠手臂的重量，不靠甩。",
             mistakes="耸肩对抗、下压过猛、用转头代替侧屈、屏气硬拉",
             easier="手只搭在头上不施力，靠头的自重",
             harder="加大侧屈，同时让同侧肩主动下沉", stealth="中",
             why="头前伸时上斜方肌一直在替深层颈屈肌干活，久了就变成持续酸胀点——就是肩井那一带按下去又酸又舒服的位置。",
             cues=("耳朵朝肩膀走，肩膀不跟着抬",
                   "牵拉感在颈侧到肩峰连成一条线",
                   "全程能正常说话，不憋气"),
             breath="吸气准备，呼气时轻压加深。",
             watch="手臂发麻、头晕立即停——那是神经被牵拉，不是拉伸到位。"),

    Exercise("levator_stretch", "肩胛提肌拉伸", "other", S, 0, 0, 30,
             muscle="肩胛提肌、颈后外侧",
             dose="30 秒 × 2 组/侧",
             key="先低头，再把下巴转向对侧腋窝方向，同侧手轻压后脑往下；感觉在颈后偏外侧、肩胛骨内上角。",
             mistakes="只转头不低头（变成拉伸斜角肌）、下压过猛、耸肩",
             easier="去掉手压，只靠头的自重",
             harder="手轻压，同时对侧手把肩胛往下沉", stealth="中",
             why="肩胛提肌从颈椎一路连到肩胛骨内上角，头前伸时既被拉长又被迫收缩，是最常「打结」的一条，痛起来常被当成落枕。",
             cues=("先低头再转头，顺序不能反",
                   "方向朝对侧腋窝，不是朝肩膀",
                   "同侧肩保持下沉，不耸起来"),
             breath="呼气时把头往下带一点，别屏气硬压。",
             watch="出现眩晕、视物旋转立即停——可能涉及椎动脉供血，不要继续。"),

    Exercise("breath_46", "4-6 呼吸", "other", S, 0, 0, 120,
             muscle="膈肌、副交感神经",
             dose="2 分钟",
             key="鼻吸 4 秒、口呼 6 秒，吸气时肋骨向两侧与后背扩张。",
             mistakes="只鼓肚子、耸肩式吸气、越练越晕",
             easier="缩短为 3-4 呼吸", harder="延长呼气到 8 秒", stealth="极高",
             why="呼气长于吸气会提高副交感张力，是唯一能当场把「紧绷感」降下来的动作。放在训练末尾收尾，作用比多做一组更大。",
             cues=("吸气 4 秒，把肋骨往两侧和后背撑开",
                   "呼气 6 秒，肩全程不动",
                   "结束时应该更松，而不是更累"),
             breath="本身就是呼吸练习；如果头晕，说明换气过度，恢复自然呼吸。",
             watch="头晕、手脚发麻立即停，改回自然呼吸。"),

    Exercise("ankle_pump", "踝泵", "other", R, 0, 20, 0,
             muscle="小腿肌群、下肢循环",
             dose="20 次",
             key="勾脚到极限停 1 秒，再绷脚到极限停 1 秒；坐姿即可完成。",
             mistakes="幅度小、速度快、坐着完全不动腿",
             easier="减小幅度", harder="坐姿抬腿做抗阻", stealth="极高",
             why="完全坐着就能做的循环动作，会议里、打电话时都能做，隐蔽度最高，是久坐党的最低成本保险。",
             cues=("勾脚勾到极限，停 1 秒",
                   "绷脚绷到极限，停 1 秒",
                   "幅度要满，速度要慢"),
             breath="自然呼吸。",
             watch="单侧小腿突然肿胀、发热、疼痛，疑似血栓，禁止按摩，尽快就医。"),
]

_BY_CODE = {e.code: e for e in EXERCISES}

# 报表列 → (取哪个字段, 怎么合并)
RULES = {
    "squat":    ("sets",    "sum"),
    "wall_sit": ("seconds", "max"),
    "core":     ("seconds", "sum"),
    "calf":     ("reps",    "sum"),
    "scap":     ("reps",    "sum"),
}

# 默认目标，可被 config.targets 覆盖
DEFAULT_TARGETS = {"squat": 3, "wall_sit": 40, "core": 50, "calf": 30}
# 可选目标：默认不纳入完成率，勾选后与上面四项同等对待
OPTIONAL_TARGETS = {"scap": 20}
ALL_TARGETS = {**DEFAULT_TARGETS, **OPTIONAL_TARGETS}
TARGETS = DEFAULT_TARGETS            # 兼容旧引用
DEFAULT_GETUP = 6

# 指标 → 由哪个动作贡献；标签一律从动作名派生，避免出现第二套叫法
METRIC_TO_EXERCISE = {
    "squat": "squat",
    "wall_sit": "wall_sit",
    "core": "core_brace",
    "calf": "calf_raise",
    "scap": "scap_retract",
}
METRIC_UNIT = {"squat": "组", "wall_sit": "秒", "core": "秒", "calf": "次", "scap": "次"}


def metric_label(metric: str) -> str:
    """生成与动作库完全一致的名字，并注明是单组还是累计。"""
    ex = by_code(METRIC_TO_EXERCISE.get(metric, ""))
    base = ex.name if ex else metric
    field, rule = RULES.get(metric, ("", "sum"))
    if field == "seconds":
        return f"{base}{'单组' if rule == 'max' else '累计'}（秒）"
    return f"{base}（{METRIC_UNIT.get(metric, '')}）"


# 报表列顺序：C 起身次数由条数算，其余五项在此
REPORT_COLUMNS = ["squat", "wall_sit", "core", "calf", "scap"]


def by_code(code: str):
    return _BY_CODE.get(code)


def name_of(code: str) -> str:
    ex = _BY_CODE.get(code)
    return ex.name if ex else code


def default_amount(ex: Exercise) -> dict:
    if ex.kind == SR:
        return {"sets": ex.default_sets, "reps": ex.default_reps, "seconds": 0}
    if ex.kind == R:
        return {"sets": 0, "reps": ex.default_reps, "seconds": 0}
    return {"sets": 0, "reps": 0, "seconds": ex.default_secs}


def amount_text(ex: Exercise, sets: int, reps: int, seconds: int) -> str:
    if ex.kind == SR:
        return f"{sets}×{reps}"
    if ex.kind == R:
        return f"{reps} 次"
    return f"{seconds} 秒"


# ---------------- 今日目标 ----------------
# 「今日目标」以动作 code 为单位，13 个动作都能纳入，不只是有报表列的那五项。
# 目标值用动作自己的自然单位：组数类按组、次数类按次、时长类按秒。
FIELD_UNIT = {"sets": "组", "reps": "次", "seconds": "秒"}
_KIND_FIELD = {SR: "sets", R: "reps", S: "seconds"}


def goal_field(code: str):
    """返回 (量字段, 合并方式)。报表五项沿用 RULES（静蹲取单组最大值），
    其余动作按类型推，一律累加。"""
    ex = _BY_CODE.get(code)
    if ex is None:
        return "", "sum"
    if ex.metric in RULES:
        return RULES[ex.metric]
    return _KIND_FIELD.get(ex.kind, ""), "sum"


def goal_unit(code: str) -> str:
    return FIELD_UNIT.get(goal_field(code)[0], "")


def goal_step(code: str) -> int:
    """拖动步长：秒数 5 秒一档，组数/次数按 1。"""
    return 5 if goal_field(code)[0] == "seconds" else 1


def goal_label(code: str) -> str:
    """今日页 / 设置页的名字。报表五项沿用原有叫法，其余标「累计」。"""
    ex = _BY_CODE.get(code)
    if ex is None:
        return code
    if ex.metric in RULES:
        return metric_label(ex.metric)
    tail = "累计" if goal_field(code)[0] == "seconds" else ""
    return f"{ex.name}{tail}（{goal_unit(code)}）"


def default_target(code: str) -> int:
    """没配过目标时的默认值：报表五项用原默认，其余取动作自身剂量。"""
    ex = _BY_CODE.get(code)
    if ex is None:
        return 0
    if ex.metric in ALL_TARGETS:
        return ALL_TARGETS[ex.metric]
    base = {"sets": ex.default_sets, "reps": ex.default_reps,
            "seconds": ex.default_secs}.get(goal_field(code)[0], 0)
    return max(1, int(base))


# 默认只纳入与报表默认四列对应的动作，其余在「动作库」里点 ☆ 加入
DEFAULT_GOAL_CODES = [METRIC_TO_EXERCISE[m] for m in DEFAULT_TARGETS
                      if m in METRIC_TO_EXERCISE]
# 所有动作的默认目标，供配置缺键时兜底
ALL_GOAL_TARGETS = {e.code: default_target(e.code) for e in EXERCISES}
DEFAULT_GOAL_TARGETS = {c: ALL_GOAL_TARGETS[c] for c in DEFAULT_GOAL_CODES}
EXERCISE_ORDER = [e.code for e in EXERCISES]
