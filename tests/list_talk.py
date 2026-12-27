"""One list of every kind that holds a value an item, shared by the modules that change them in many wordings.

A corrected list is held against a new conversation that writes the list with that value from the start, so what is expected never
comes from the code that corrects."""
import re

from .spec_talk import Talk

# kind: (the text around the items, how a value is written, three items, a step to change one by, a new item)
KO = {
    "spent": ("지출 목록: {}", "{}원", (("숙박", 90000), ("연료", 40000), ("간식", 7000)), 1000, ("기념품", 12000)),
    "split": ("정산: {}", "{}원", (("보라", 40000), ("재민", 10000), ("유진", 25000)), 1000, ("찬호", 5000)),
    "score": ("점수: {}", "{}점", (("보라", 81), ("재민", 64), ("유진", 92)), 3, ("찬호", 70)),
    "stock": ("재고 표: {}", "{}개", (("볼트", 40), ("너트", 25), ("와셔", 60)), 4, ("나사", 12)),
    "vote": ("투표: {}", "{}표", (("산", 12), ("바다", 9), ("계곡", 4)), 2, ("호수", 3)),
    "ledger": ("가계부: {}", "{}원", (("월급", 3100000), ("관리비", 210000), ("학원비", 350000)), 10000, ("보험료", 90000)),
    "pay": ("직원 급여: {}", "{}원", (("보라", 3000000), ("재민", 3400000), ("유진", 2900000)), 100000, ("찬호", 3100000)),
    "recipe": ("레시피 2인분: {}", "{}g", (("쌀", 180), ("콩나물", 120), ("간장", 20)), 10, ("참기름", 8)),
    "portfolio": ("포트폴리오: {}", "{}원", (("금", 3000000), ("펀드", 5000000), ("예금", 2000000)), 100000, ("국채", 1000000)),
    "subs": ("구독 목록: {}", "{}원", (("티빙", 13500), ("웨이브", 10900), ("밀리", 9900)), 1000, ("왓챠", 7900)),
    "agenda": ("회의 안건: {}", "{}분", (("근황", 10), ("채용", 25), ("예산", 15)), 5, ("마무리", 5)),
    "cost": ("원가표: {}", "{}원", (("원단", 12000), ("단추", 800), ("공임", 9000)), 100, ("상자", 600)),
    "series": ("월 매출: {}", "{}원", (("4월", 2000000), ("5월", 2600000), ("6월", 2340000)), 10000, ("7월", 2500000)),
    "meals": ("식단: {}", "{}kcal", (("국밥", 620), ("샐러드", 230), ("파스타", 710)), 20, ("두유", 120)),
    "workout": ("운동 기록: {}", "{}분", (("스쿼트", 30), ("수영", 45), ("요가", 20)), 5, ("줄넘기", 10)),
    "shopping": ("장보기 목록: {}", "{}개", (("두부", 2), ("양파", 5), ("라면", 4)), 1, ("호박", 1)),
    "plan": ("일정 짜줘: {}, 시작일 2027-05-03", "{}일", (("조사", 4), ("집필", 8), ("교정", 3)), 2, ("배포", 1)),
}
EN = {
    "spent": ("Expenses: {}", "{}", (("hotel", 90000), ("petrol", 40000), ("snacks", 7000)), 1000, ("gifts", 12000)),
    "split": ("Split the bill: {}", "{}", (("Mia", 40000), ("Noah", 10000), ("Owen", 25000)), 1000, ("Zoe", 5000)),
    "score": ("Scores: {}", "{}", (("Mia", 81), ("Noah", 64), ("Owen", 92)), 3, ("Zoe", 70)),
    "stock": ("Stock list: {}", "{}", (("bolts", 40), ("nuts", 25), ("washers", 60)), 4, ("screws", 12)),
    "vote": ("Votes: {}", "{}", (("Rome", 12), ("Oslo", 9), ("Lima", 4)), 2, ("Bern", 3)),
    "ledger": ("Household budget: {}", "{}", (("salary", 3100000), ("gas", 210000), ("school", 350000)), 10000, ("insurance", 90000)),
    "recipe": ("Recipe for 2: {}", "{} g", (("rice", 180), ("beans", 120), ("oil", 20)), 10, ("salt", 8)),
    "subs": ("Subscriptions: {}", "{}", (("Hulu", 13500), ("Max", 10900), ("Audible", 9900)), 1000, ("Dropbox", 7900)),
    "agenda": ("Agenda: {}", "{} min", (("news", 10), ("hiring", 25), ("money", 15)), 5, ("wrapup", 5)),
    "meals": ("Meals: {}", "{} kcal", (("oatmeal", 350), ("pasta", 720), ("salad", 210)), 20, ("yogurt", 120)),
    "shopping": ("Shopping list: {}", "{}", (("onions", 6), ("rice", 2), ("tea", 4)), 1, ("jam", 1)),
    "plan": ("Schedule: {}, start 2027-05-03", "{} days", (("research", 4), ("writing", 8), ("proofing", 3)), 2, ("launch", 1)),
}


def written(shape, items):
    title, unit = shape[0], shape[1]
    return title.format(", ".join(f"{n} {unit.format(v)}" for n, v in items))


def state(talk):
    """Every value of the conversation, the items by their names: an item keeps its number, and a list written anew counts from one."""
    values = talk.values()
    out = {}
    refs = {c.id: c.source_ref for c in talk.agent.repo.read_state("main")}
    for cid, v in values.items():
        if "#" in cid or cid.startswith("list") is False:
            continue
        m = re.fullmatch(r"(list\d+)\.([a-z]+)(\d+)", cid)
        if m:
            numbers = refs[m[1] + ".items"].split(":")[1].split()
            if m[3] not in numbers:
                continue   # kept for the history of an item that is gone
            cid = f"{m[1]}.{m[2]}:{values[m[1] + '.items'].split(', ')[numbers.index(m[3])]}"
        if v is not None:
            out[cid] = v
    return out


def begin(case, shape, items, lang):
    return Talk(case, written(shape, items), lang=lang)
