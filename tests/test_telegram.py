"""Telegram channels: parsing posts of each format and the vacancy label. The posts are made up, but follow the
channels' layout; most channels are Russian-language, so the post samples are in Russian."""
from datetime import UTC, datetime

import pytest
from conftest import FakeHttp

from jobhunter import telegram as tg

WHEN = datetime(2026, 11, 10, 12, 0, tzinfo=UTC)


def parse(channel, raw, post_id=101):
    return tg.PARSERS[channel](channel, post_id, WHEN, raw)


def test_youritjob():
    raw = ("<b>Senior Python Developer, Acme, Remote</b><br/>"
           "Зарплата: от 4000 до 5500 EUR<br/>Стек: Python, FastAPI, PostgreSQL<br/>"
           '<a href="https://acme.example/careers/python">Откликнуться</a> или @acme_hr<br/>#remote #python')
    (job,) = parse("youritjob", raw)
    assert (job.title, job.company) == ("Senior Python Developer", "Acme")
    assert "remote" in job.location
    assert job.salary.startswith("Зарплата")
    assert job.url == "https://acme.example/careers/python" and job.contact == "@acme_hr"
    assert job.post_url == "https://t.me/youritjob/101"


def test_youritjob_skips_digest():
    assert parse("youritjob", "<b>Дайджест вакансий за неделю</b><br/>…") == []


def test_af_job_board_collection():
    raw = ("<b>Acme</b> сейчас активно нанимает, работа удалённо из любой точки мира:<br/><br/>"
           "Python Developer<br/>💰 $4000–5000<br/>"
           '👉 <a href="https://acme.example/jobs/1">Apply</a><br/><br/>'
           "Data Engineer<br/>📍 Berlin<br/>💻 Office<br/>"
           '👉 <a href="https://acme.example/jobs/2">Apply</a>')
    py, data = parse("af_job_board", raw)
    assert (py.title, py.company, py.url) == ("Python Developer", "Acme", "https://acme.example/jobs/1")
    assert "remote" in py.location and "Worldwide" in py.location and py.salary == "$4000–5000"
    assert data.title == "Data Engineer" and "Berlin" in data.location and "onsite" in data.location


def test_habr_digest():
    # as in the channel: a link wraps "<Title> в <Company>"
    raw = ('Вакансии в бэкенде.<br/><br/><a href="https://u.habr.com/abc" target="_blank">Python-разработчик в Acme</a>.'
           ' Москва. Можно удаленно.<br/><br/><a href="https://u.habr.com/def">Go-разработчик в Beta</a>. Варшава.'
           "<br/>#remote")
    py, go = parse("habr_career", raw)
    assert (py.title, py.company, py.url) == ("Python-разработчик", "Acme", "https://u.habr.com/abc")
    assert not py.full_text and "remote" in py.location
    assert go.company == "Beta"


def test_zarubezhom_abroad_remote():
    raw = ("<b>Senior Python Developer в Acme</b><br/>📍 Удалённо (вне РФ и РБ)<br/>💎 Python, Django<br/>"
           'Узнать подробнее о вакансии можно <a href="https://acme.example/jobs/7">тут</a>')
    (job,) = parse("zarubezhom_jobs", raw)
    assert (job.title, job.company) == ("Senior Python Developer", "Acme")
    assert job.location == "Remote, worldwide"
    assert job.url == "https://acme.example/jobs/7"


def test_relocatesme_company_line():
    raw = ("<b>Backend Engineer (Python)</b><br/>Удалённо (можно за пределами РФ)<br/>"
           "Компания: Acme — платёжный сервис<br/>ЗП: 4000–5000 €<br/>"
           'Откликнуться: <a href="https://acme.example/careers/backend">ссылка</a>')
    (job,) = parse("relocatesme", raw)
    assert (job.title, job.company) == ("Backend Engineer (Python)", "Acme")
    assert job.salary == "4000–5000 €" and job.url == "https://acme.example/careers/backend"
    assert "worldwide" in job.location


def test_relocatesme_short_line_and_ads():
    raw = '<b>Python Developer</b> <a href="https://acme.example/jobs/9">→</a><br/>Senior · #hybrid · Warsaw'
    (job,) = parse("relocatesme", raw)
    assert job.company == "—" and job.location == "hybrid, Warsaw"
    assert parse("relocatesme", "<b>Курс по IELTS со скидкой</b><br/>Записывайтесь!") == []


def test_jobs404_post():
    raw = ("Senior Python Developer (Payments) в Acme<br/><br/>Удалённо, Португалия. Контракт на 6+ месяцев<br/><br/>"
           "Требования: 6+ лет, Python, PostgreSQL<br/><br/>Стек: Python, Django, Celery<br/><br/>"
           'Acme <a href="https://acme.example/">⟶</a> - платёжная платформа.<br/><br/>'
           'Откликнуться тут <a href="https://acme.example/careers/436">ссылка</a><br/><br/>'
           '#python <a href="?q=%23python">#</a>')
    (job,) = parse("jobs404", raw)
    assert (job.title, job.company) == ("Senior Python Developer (Payments)", "Acme")
    assert job.location == "Remote, Португалия" and job.salary == ""  # «6+ месяцев» is not a salary range
    assert job.url == "https://acme.example/careers/436"  # the apply link, not the company site
    assert "Django" in job.text and job.full_text


def test_jobs404_worldwide_salary_and_office():
    raw = ("Senior Backend Engineer в Acme<br/>Fully Remote, из любой страны. €150–190K плюс опцион<br/>"
           'Откликнуться тут <a href="https://jobs.example/acme/1">ссылка</a>')
    (job,) = parse("jobs404", raw)
    assert job.location == "Remote, worldwide" and job.salary == "€150–190K плюс опцион"
    raw = ("Staff Software Engineer в Acme<br/>Лиссабон, Португалия. Гибрид, офис в старом городе<br/>"
           "Вилка: €8 000–9 000 gross в месяц<br/>"
           'Откликнуться тут <a href="https://updatecv.example/jobs?job=2">ссылка</a>')
    (job,) = parse("jobs404", raw)
    assert job.location == "Лиссабон, Португалия, hybrid"
    assert job.salary == "€8 000–9 000 gross в месяц"
    raw = ("QA Engineer в Acme<br/>Удалённо, из любой страны ЕС<br/>"
           'Откликнуться тут <a href="https://jobs.example/acme/5">ссылка</a>')
    assert parse("jobs404", raw)[0].location == "Remote, ЕС"


def test_jobs404_digest_and_ads():
    raw = ("Подборка свежих REMOTE-вакансий в зарубежных IT-компаниях<br/><br/>💎 Разработка и QA<br/><br/>"
           '• Senior Backend Engineer (Python) в Acme <a href="https://jobs.example/acme/7">⟶</a><br/>'
           '• QA Engineer в Globex <a href="https://jobs.example/globex/3/apply">⟶</a> (Испания)<br/>')
    first, second = parse("jobs404", raw)
    assert (first.title, first.company, first.location) == ("Senior Backend Engineer (Python)", "Acme", "Remote")
    assert first.url == "https://jobs.example/acme/7" and not first.full_text
    assert (second.company, second.location) == ("Globex", "Remote, Испания")
    assert parse("jobs404", "Проверим ваше резюме перед откликом!<br/>Пишите @cv_bot") == []


def test_jobs404_long_digest_line_is_fast():
    """A digest line «• x в x в …» without a link: a regex on it backtracked for minutes."""
    assert parse("jobs404", "Подборка<br/>• " + "x в " * 30000) == []


def test_jtbl_domain_instead_of_company():
    raw = ("<b>Python Developer в Fintech</b><br/>#python #remote<br/>Требования: Python, Kafka<br/>"
           "Локация: 📍удалённо из любой точки мира<br/>Контакт для отклика: @fintech_hr")
    (job,) = parse("jtbl_vacancy", raw)
    assert job.company == "Fintech (company not named)"
    assert job.location == "Remote worldwide" and job.contact == "@fintech_hr"


def test_job_python():
    raw = ("#вакансия #python<br/><b>Acme</b><br/><b>Senior Python Developer</b><br/>"
           "Зарплата 4500–6000 EUR<br/>Формат работы: удалённо из любой точки мира<br/>"
           '<a href="https://acme.example/vacancy/1">Подробнее</a>')
    (job,) = parse("job_python", raw)
    assert (job.company, job.title) == ("Acme", "Senior Python Developer")
    assert "worldwide" in job.location and job.salary.startswith("Зарплата")
    assert job.url == "https://acme.example/vacancy/1"


def test_pythonrabota_and_telegraph():
    raw = ('<b>Python Developer</b> | <a href="https://telegra.ph/Python-Developer-11-10">Смотреть вакансию</a><br/>'
           "Формат: удалённо<br/>Компания: Acme<br/>ЗП: 3000–4000 $")
    (job,) = parse("pythonrabota", raw)
    assert (job.title, job.company, job.salary) == ("Python Developer", "Acme", "3000–4000 $")
    assert not job.full_text
    page = {"result": {"content": [{"tag": "p", "children": ["Локация: удалённо, Польша"]},
                                   {"tag": "p", "children": ["Стек: Python, asyncio"]}]}}
    import json
    tg.fill_telegraph(FakeHttp({"https://api.telegra.ph/getPage/Python-Developer-11-10": json.dumps(page)}), job)
    assert job.full_text and "asyncio" in job.text
    assert job.location.startswith("Remote, Польша")


def test_offer_inside():
    # as in the channel: a link wraps the bold title, " в <Company>" is a separate <b>
    raw = ('<a href="https://jobs.lever.co/acme/1" target="_blank"><b>Python Engineer</b></a><b> в Acme</b><br/><br/>'
           '<tg-emoji emoji-id="1"><i class="emoji" style="x"><b>🤩</b></i></tg-emoji> Где угодно<br/><br/>Делают платежи')
    (job,) = parse("JobOfferInside", raw)
    assert (job.title, job.company, job.url) == ("Python Engineer", "Acme", "https://jobs.lever.co/acme/1")
    assert job.location == "Remote, Worldwide"


def test_hiddengurus_needs_company():
    raw = ("<b>Senior Python Developer</b><br/>🏢 Компания: Acme<br/>💰 ЗП: 4000–5000 $<br/>"
           "🌍 Формат: Удалённо (РФ)<br/>📩 Отклик: @acme_hr")
    (job,) = parse("hiddengurus", raw)
    assert job.company == "Acme" and job.salary == "4000–5000 $" and job.contact == "@acme_hr"
    assert "Russia" in job.location
    assert parse("hiddengurus", "<b>Как копить на пенсию</b><br/>Статья") == []


def test_opento_digest():
    raw = ('<b>Senior Python Developer / Acme</b> <a href="https://wantapply.com/a?x=1&amp;amp;utm=tg">→</a><br/>'
           "Remote, Europe. Salary: €5000 - €6000<br/>"
           '<b>Middle+ / Senior Backend Engineer / Beta</b> <a href="https://wantapply.com/b">→</a><br/>Warsaw')
    a, b = parse("opento_dev", raw)
    assert (a.title, a.company, a.location) == ("Senior Python Developer", "Acme", "Remote, Europe")
    assert a.salary.startswith("Salary: €5000") and a.url == "https://wantapply.com/a?x=1&utm=tg"
    assert (b.title, b.company) == ("Middle+ / Senior Backend Engineer", "Beta")  # "/" inside the title
    assert not a.full_text  # a digest: the post has only a line about the vacancy


def _tags(*names):
    return " ".join(f'<a href="?q=%23{n}">#{n}</a>' for n in names) + "<br/><br/>"


def test_cyithr_title_line_and_fields():
    # title as the first line, place at the end: «… на Кипр (гибрид)»
    (a,) = parse("cyithr", _tags("vacancy", "python", "Cyprus") + "Ищем Product Engineer (Python) на Кипр (гибрид)"
                 "<br/><br/>Мы — продуктовая компания.<br/>Зарплата: 5000–6000 € net<br/>Резюме: @acme_hr")
    assert (a.title, a.company) == ("Product Engineer (Python)", "—")
    assert a.location == "Cyprus, hybrid" and a.salary.startswith("Зарплата") and a.contact == "@acme_hr"
    # «Title в Company», the format on the next line
    (b,) = parse("cyithr", _tags("vacancy", "remote") + "Head of Backend в Acme<br/>Удаленно, full-time, Европа")
    assert (b.title, b.company) == ("Head of Backend", "Acme") and "remote" in b.location
    # fields «Должность / Локация / Компания»
    (c,) = parse("cyithr", _tags("vacancy") + "Должность: Fullstack Developer (React / Python)<br/>"
                 "Локация: Office (Cyprus, Limassol)<br/>Компания: НДА")
    assert (c.title, c.company, c.location) == ("Fullstack Developer (React / Python)", "НДА", "Cyprus, onsite")


def test_cyithr_company_in_place_line_and_intro():
    # the company comes from the place line; bold Unicode -> plain letters
    (a,) = parse("cyithr", _tags("vacancy") + "🚀 𝗦𝗲𝗻𝗶𝗼𝗿 Backend Engineer<br/>📍 ACME LIMITED | Лимассол, Кипр | Офис")
    assert (a.title, a.company, a.location) == ("Senior Backend Engineer", "ACME LIMITED", "Cyprus, onsite")
    # a long intro first: the title is below, requirement lines are not taken
    intro = "Привет! " + "Мы растём и расширяем команду, " * 4
    (b,) = parse("cyithr", f"{intro}<br/>3+ years of Python experience<br/>Python Developer<br/>📍 Poland / Cyprus")
    assert b.title == "Python Developer" and b.location == "Cyprus, Poland"


def test_cyithr_long_text_is_fast():
    import time

    start = time.perf_counter()
    parse("cyithr", "x" * 100_000 + "<br/>📍 " + "A" * 100_000)
    assert time.perf_counter() - start < 1


@pytest.mark.parametrize("channel", ["deffic_vacancies", "vibecodingjob", "jobscode"])
def test_freeform_glued_fields(channel):
    # the «Компания:» field is glued to the title, the format is in «Локация:» and a hashtag
    raw = (_tags("ищу", "python", "удаленка") + "<b>Fullstack Developer (Python / FastAPI + React)</b>Компания: Acme<br/>"
           "Локация: Удалённо (фокус на EU)<br/>Зарплата: $2 000 – 3 000 / мес.<br/>Контакты для отклика: @acme_hr")
    (job,) = parse(channel, raw)
    assert (job.title, job.company, job.location) == ("Fullstack Developer (Python / FastAPI + React)", "Acme", "remote")
    assert job.salary.startswith("$2 000") and job.contact == "@acme_hr"


def test_freeform_company_and_role_block():
    # «💼 Компания и роль», then «- Acme — Title»; the format as a heading and the line below
    raw = (_tags("вакансия", "python") + "💼 Компания и роль<br/>- Acme — Старший разработчик Python<br/>"
           "- Опыт работы: 3–6 лет<br/>📍 Формат работы<br/>Можно удалённо")
    (job,) = parse("deffic_vacancies", raw)
    assert (job.title, job.company, job.location) == ("Старший разработчик Python", "Acme", "remote")
    # company and role on two lines
    (b,) = parse("deffic_vacancies", "💼 Компания и роль<br/>Beta<br/>Senior Python Developer (Django)<br/>Формат: гибрид")
    assert (b.title, b.company, b.location) == ("Senior Python Developer (Django)", "Beta", "hybrid")


def test_freeform_title_line_prefix_and_body_format():
    # «We’re looking for a …»: the title without the tail of the phrase, the format as a line of the text
    raw = ("#jobopening #python<br/>We’re looking for a Senior Python Engineer to join an international fintech."
           "<br/>Work format: Remote (UTC+2 to UTC+4) time zones.<br/>English: C1")
    (job,) = parse("deffic_vacancies", raw)
    assert (job.title, job.location) == ("Senior Python Engineer", "remote")
    # «Title в «Company»», fields with a dash
    (b,) = parse("vibecodingjob", "Python Backend Developer (AI Agents) в «Глобекс»<br/>Формат: удалённо")
    assert (b.title, b.company) == ("Python Backend Developer (AI Agents)", "Глобекс")
    (d,) = parse("deffic_vacancies", "🔆Должность -  Разработчик Python, Senior<br/>🔶Компания - Acme<br/>Удалённо")
    assert (d.title, d.company, d.location) == ("Разработчик Python, Senior", "Acme", "remote")
    # «Title · Remote», «Title — Company»
    (e,) = parse("jobscode", "#vacancy<br/>Backend Engineer (Python) · Remote<br/>Мы — продуктовая команда")
    assert (e.title, e.location) == ("Backend Engineer (Python)", "remote")
    (f,) = parse("jobscode", "QA Automation Engineer (Python) — Acme<br/>📍 Ереван | гибрид")
    assert (f.title, f.company, f.location) == ("QA Automation Engineer (Python)", "Acme", "Ереван, hybrid")


def test_freeform_skips_resumes_and_posts_without_role():
    assert parse("vibecodingjob", _tags("резюме", "python") + "Senior Python Developer<br/>Ищу удалённую работу") == []
    assert parse("jobscode", "#новости<br/>Итоги года на рынке IT<br/>Рассказываем, что изменилось") == []


def test_freeform_long_text_is_fast():
    import time

    start = time.perf_counter()
    parse("deffic_vacancies", "Python Developer<br/>" + "x" * 100_000 + "<br/>Компания: " + "A" * 100_000)
    parse("deffic_vacancies", "Ищем" + " Python Developer" * 6_000 + "<br/>📍 " + "в" * 100_000)
    assert time.perf_counter() - start < 1


_VJ_URL = "https://vibejobs.ru/jobs/senior-python-acme-0a1b2c3d"


def _vj_post(title, place, pay="По договорённости"):
    emoji = '<i class="emoji" style="x"><b>{}</b></i>'
    return (f"<b>{title}</b><br/><br/>{emoji.format('🏢')} Acme<br/>{emoji.format('💰')} {pay}<br/>"
            f"{emoji.format('📍')} {place}<br/><br/>Acme делает платежи. Стек: Python…<br/><br/>"
            f'<a href="?q=%23Python">#Python</a><br/><br/>'
            f'<a href="{_VJ_URL}?utm_source=telegram&amp;amp;utm_medium=social">Подробнее и откликнуться →</a>')


def test_vibejobs_post():
    (job,) = parse("vibejobsru", _vj_post("Senior Python-разработчик", "Удаленка - Онлайн", "250 000–300 000 ₽"))
    assert (job.title, job.company, job.location, job.salary) == (
        "Senior Python-разработчик", "Acme", "remote", "250 000–300 000 ₽")
    assert job.url == _VJ_URL and not job.full_text
    (b,) = parse("vibejobsru", _vj_post("Backend Engineer", "Не указано", "481 300–574 300 $"))
    assert b.location == "" and b.salary == ""  # hundreds of thousands of dollars do not go into the salary base
    assert parse("vibejobsru", "<b>Дайджест недели</b><br/>Без ссылки на вакансию") == []


def _vj_page(location_type="", fmt="Офис", place="Дубай, ОАЭ"):
    import json

    posting = {"@type": "JobPosting", "title": "Senior Python Developer", "description":
               "<p>Python, FastAPI, PostgreSQL. Full-time. Поддержка релокации.</p>",
               "hiringOrganization": {"@type": "Organization", "name": "Acme"}}
    if location_type:
        posting["jobLocationType"] = location_type
    return (f'<script type="application/ld+json">{json.dumps(posting, ensure_ascii=False)}</script>'
            f'<div class="facts"><div><small>Формат</small><b>{fmt}</b></div>'
            f'<div><small>Локация</small><b>{place}</b></div></div>')


def test_fill_vibejobs_reads_text_and_place():
    (job,) = parse("vibejobsru", _vj_post("Senior Python Developer", "Не указано"))
    tg.fill_vibejobs(FakeHttp({_VJ_URL: _vj_page()}), job)
    assert job.full_text and "FastAPI" in job.text and job.location == "Дубай, ОАЭ, onsite"
    (remote,) = parse("vibejobsru", _vj_post("Senior Python Developer", "Не указано"))
    tg.fill_vibejobs(FakeHttp({_VJ_URL: _vj_page("TELECOMMUTE", "Удаленка", "Не указана")}), remote)
    assert remote.location == "remote"
    (gone,) = parse("vibejobsru", _vj_post("Senior Python Developer", "Не указано"))
    tg.fill_vibejobs(FakeHttp({}), gone)  # a 404 page leaves the post as it was
    assert not gone.full_text and gone.location == ""


def test_collect_opens_vibejobs_page_only_when_needed(monkeypatch, tmp_path, use_settings):
    """The vibejobs.ru page is opened for a fitting title without a place; not for another role or an office."""
    from jobhunter import progress

    monkeypatch.setattr(progress, "PROGRESS_FILE", tmp_path / "progress.json")
    use_settings(telegram={"channels": ["vibejobsru"]})
    posts = [
        (1, WHEN, _vj_post("Senior Python Developer", "Не указано"), False),
        (2, WHEN, _vj_post("Frontend-разработчик React", "Не указано").replace("0a1b2c3d", "ffff"), False),
        (3, WHEN, _vj_post("Python-разработчик", "Тбилиси").replace("0a1b2c3d", "eeee"), False),
    ]
    monkeypatch.setattr(tg, "fetch_posts", lambda http, channel, cutoff: posts)
    http = FakeHttp({_VJ_URL: _vj_page("TELECOMMUTE", "Удаленка", "Не указана")})
    jobs, _ = tg.collect(http)
    assert http.calls == [_VJ_URL]
    assert [(j.title, j.location, j.full_text) for j in jobs] == [("Senior Python Developer", "remote", True)]


def test_fetch_posts_reads_page_and_cutoff():
    def message(n, when, text):
        return (f'<div class="tgme_widget_message_wrap"><div data-post="chan/{n}">'
                f'<div class="tgme_widget_message_text js-message_text" dir="auto">{text}</div>'
                f'<time datetime="{when}" class="time">12:00</time></div></div>')
    page = message(1, "2026-10-01T10:00:00+00:00", "old") + message(2, "2026-11-10T10:00:00+00:00", "<b>new</b>")
    posts = tg.fetch_posts(FakeHttp({"https://t.me/s/chan": page}), "chan", datetime(2026, 11, 1, tzinfo=UTC))
    assert [(p[0], p[2]) for p in posts] == [(2, "<b>new</b>")]


def test_fetch_posts_page_without_dates():
    # no post date was parsed — the page does not break reading the channel (min() over an empty list)
    page = ('<div class="tgme_widget_message_wrap"><div data-post="chan/1">'
            '<div class="tgme_widget_message_text js-message_text" dir="auto">text</div>'
            '<time datetime="not a date" class="time">12:00</time></div></div><div data-before="1"></div>')
    assert tg.fetch_posts(FakeHttp({"https://t.me/s/chan": page}), "chan", datetime(2026, 11, 1, tzinfo=UTC)) == []


@pytest.mark.parametrize("location,label", [
    ("Remote, Poland", "✅"), ("Warsaw, office", "✅ Poland"), ("remote", "❓ remote, region not stated"),
])
def test_classify_labels(location, label):
    job = tg.TgJob(channel="c", posted=WHEN, title="Senior Python Developer", company="Acme", location=location,
                   salary="", url="", contact="", post_url="", text="Python, FastAPI, PostgreSQL. Full-time.")
    assert tg.classify(job)
    assert job.label.startswith(label)


@pytest.mark.parametrize("location,text", [
    ("Berlin, office", "Python developer"),
    ("Remote", "Python developer. Только для граждан РФ, удалённо из России."),
    ("Remote", "Frontend developer, React"),
], ids=["foreign-office", "russia-only", "not-python-role"])
def test_classify_skips(location, text):
    job = tg.TgJob(channel="c", posted=WHEN, title="Developer" if "Frontend" not in text else "Frontend Developer",
                   company="Acme", location=location, salary="", url="", contact="", post_url="", text=text)
    assert not tg.classify(job)


# --- collect: going through the channels ---------------------------------------------------------


def _tg_job(channel, post_id, when, raw):
    title, company = raw.split("|")
    return [tg.TgJob(channel=channel, posted=when, title=title, company=company, location="Remote", salary="",
                     url=f"https://agg.example/{post_id}" if company == "Agg" else f"https://acme.example/{post_id}",
                     contact="", post_url=f"https://t.me/{channel}/{post_id}")]


def test_collect(monkeypatch, tmp_path, caplog, use_settings):
    """A failing channel, forwarded posts, a broken post, duplicates across channels and the aggregator link check."""
    from jobhunter import progress

    monkeypatch.setattr(progress, "PROGRESS_FILE", tmp_path / "progress.json")
    use_settings(telegram={"channels": ["down", "one", "two"], "aggregator_hosts": ["agg.example"]})
    older, newer = datetime(2026, 11, 1, tzinfo=UTC), datetime(2026, 11, 5, tzinfo=UTC)
    posts = {
        "one": [(1, older, "Python Dev|Acme", False), (2, newer, "Forward|Other", True), (3, newer, "boom", False)],
        "two": [(4, newer, "Python  dev|ACME", False), (5, newer, "Backend|Agg", False)],
    }

    def fetch_posts(http, channel, cutoff):
        if channel == "down":
            raise tg.FetchError("HTTP 500")
        return posts[channel]

    monkeypatch.setattr(tg, "fetch_posts", fetch_posts)
    monkeypatch.setattr(tg, "PARSERS", {})  # every channel uses the default parser
    monkeypatch.setattr(tg, "parse_youritjob", _tg_job)
    monkeypatch.setattr(tg, "classify", lambda job: True)
    jobs, failed = tg.collect(FakeHttp({}))
    assert failed == ["down"]
    assert "could not parse the post" in caplog.text  # the "boom" post is skipped, the rest is read
    by_company = {j.company: j for j in jobs}
    assert set(by_company) == {"ACME", "Agg"}  # the forwarded post is skipped, the Acme duplicate merged
    assert by_company["ACME"].posted == newer  # of the duplicates, the freshest
    assert by_company["Agg"].marks[-1] == "❌ link does not open (HTTP 404)"


@pytest.mark.parametrize("title,location,text,label", [
    ("Senior Python Developer", "Berlin, office", "Python, FastAPI. Full-time. We offer relocation support to Germany.",
     "🌍 office in another country"),
    ("Senior Python Developer", "Berlin, hybrid", "Python, FastAPI. Full-time.", "❓ hybrid in another country"),
    ("Senior Python Developer", "Remote, Germany", "Python, FastAPI. Full-time.", "❓ remote, tied to another country"),
], ids=["relocation", "hybrid", "remote-other-country"])
def test_classify_outside_home(title, location, text, label, use_settings):
    use_settings(country_bound_remote=True)
    job = tg.TgJob(channel="c", posted=WHEN, title=title, company="Acme", location=location,
                   salary="", url="", contact="", post_url="", text=text)
    assert tg.classify(job)
    assert job.label.startswith(label)


def test_classify_marks_other_primary_language():
    job = tg.TgJob(channel="c", posted=WHEN, title="Senior Go Backend Developer", company="Acme", location="Remote",
                   salary="", url="", contact="", post_url="", text="Go, Python for scripts, PostgreSQL. Full-time.")
    assert tg.classify(job)
    assert any("Python not primary language" in m for m in job.marks)


def test_classify_skips_part_time_and_country_bound_off(monkeypatch, use_settings):
    def job(location, text, title="Python Developer"):
        return tg.TgJob(channel="c", posted=WHEN, title=title, company="Acme", location=location,
                        salary="", url="", contact="", post_url="", text=text)

    assert not tg.classify(job("Remote", "Python, Django.", "Python Developer (part-time)"))
    use_settings(country_bound_remote=False)
    assert not tg.classify(job("Remote, Germany", "Python, Django. Full-time."))
