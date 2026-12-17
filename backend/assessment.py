from collections import defaultdict
from random import SystemRandom

from werkzeug.exceptions import BadRequest


MAX_QUESTIONS = 30
DIFFICULTIES = {'foundational', 'intermediate', 'advanced'}
random = SystemRandom()


def valid_text(value, limit):
    return isinstance(value, str) and 0 < len(value.strip()) <= limit


def validate_draft(data, publishing):
    title, summary, questions, count = (data.get(key) for key in ('title', 'summary', 'questions', 'count'))
    sections = data.get('sections', [])
    if (not valid_text(title, 150) or not isinstance(summary, str) or len(summary) > 6000
            or not isinstance(questions, list) or len(questions) > MAX_QUESTIONS
            or type(count) is not int or not 1 <= count <= MAX_QUESTIONS):
        raise BadRequest('Check the title, summary and quiz length.')
    if publishing and (not summary.strip() or len(questions) < count):
        raise BadRequest("Add a summary and enough questions for each student's quiz.")
    if not isinstance(sections, list) or len(sections) > 8:
        raise BadRequest('A lecture can contain up to eight summary sections.')
    normalized_sections = []
    for section in sections:
        if not isinstance(section, dict):
            raise BadRequest('Invalid summary section.')
        start = section.get('start')
        if (not valid_text(section.get('title'), 150) or not valid_text(section.get('summary'), 1200)
                or (start is not None and (type(start) is not int or not 0 <= start <= 7200))):
            raise BadRequest('Each summary section requires a title, text and a valid timestamp when available.')
        normalized_sections.append({'title': section['title'].strip(), 'summary': section['summary'].strip(), 'start': start})
    bank = []
    for question in questions:
        if not isinstance(question, dict):
            raise BadRequest('Invalid question.')
        kind = question.get('kind', 'multiple_choice')
        prompt, options, correct = (question.get(key) for key in ('prompt', 'options', 'correct'))
        difficulty = question.get('difficulty', 'intermediate')
        topic, explanation = question.get('topic', ''), question.get('explanation', '')
        choices = 2 if kind == 'true_false' else 4
        if (kind not in ('multiple_choice', 'true_false') or not valid_text(prompt, 1000)
                or not isinstance(options, list) or len(options) != choices
                or any(not valid_text(value, 500) for value in options)
                or type(correct) is not int or not 0 <= correct < choices):
            raise BadRequest("Check each question's options and mark one correct answer.")
        options = [value.strip() for value in options]
        lower = [value.lower() for value in options]
        if len(set(lower)) != choices or (kind == 'true_false' and lower not in (
                ['true', 'false'], ['false', 'true'], ['wahr', 'falsch'], ['falsch', 'wahr'])):
            raise BadRequest('Use distinct choices and the English or German labels for true/false items.')
        if (not isinstance(difficulty, str) or difficulty not in DIFFICULTIES
                or not isinstance(topic, str) or len(topic) > 80 or not isinstance(explanation, str) or len(explanation) > 1000
                or (publishing and (not topic.strip() or not explanation.strip()))):
            raise BadRequest('Each published question needs a topic, difficulty and answer explanation.')
        bank.append(dict(kind=kind, prompt=prompt.strip(), options=options, correct=correct, topic=topic.strip(),
                         difficulty=difficulty, explanation=explanation.strip()))
    if len({item['prompt'].lower() for item in bank}) != len(bank):
        raise BadRequest('Give each question a different prompt.')
    return dict(title=title.strip(), summary=summary.strip(), questions=bank, count=count, sections=normalized_sections)


def allocate(questions, count):
    groups = defaultdict(list)
    for question in questions:
        topic = (question.get('topic', '').strip() or 'General').lower()
        groups[(topic, question.get('difficulty', 'intermediate'))].append(question)
    quotas = {key: divmod(count * len(group), len(questions)) for key, group in groups.items()}
    remainder = count - sum(quota for quota, _ in quotas.values())
    priority = sorted(quotas, key=lambda key: (-quotas[key][1], key[0].encode('utf-16-be', 'surrogatepass'), key[1]))
    extra = set(priority[:remainder])
    return [(group, quotas[key][0] + (key in extra)) for key, group in groups.items()]


def create_booklet(questions, count):
    selected = [item for group, quota in allocate(questions, count) for item in random.sample(group, quota)]
    random.shuffle(selected)
    booklet = []
    for item in selected:
        options = random.sample(item['options'], len(item['options']))
        booklet.append(dict(prompt=item['prompt'], options=options, correct=options.index(item['options'][item['correct']])))
    return booklet
