import { assessmentPlan, difficultyLabels, maxQuestions } from '/assessment.mjs'

const app = document.querySelector('#app')
const notice = document.querySelector('#notice')
const escape = value => String(value ?? '').replace(/[&<>"']/g, char => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[char])
const processingLabels = {
  receiving: 'Receiving video',
  queued: 'Waiting to process',
  captions: 'Checking for embedded captions',
  audio: 'Preparing the audio track',
  transcribing: 'Transcribing the lecture',
  drafting: 'Generating the summary and questions'
}
const processingLabel = lecture => processingLabels[lecture.processing_stage] || 'Processing the lecture'
const names = { draft: 'Draft', published: 'Published', processing: 'Processing', failed: 'Needs attention' }
const formatDate = value => new Intl.DateTimeFormat('en-GB', { dateStyle: 'medium', timeStyle: 'short' }).format(new Date(value))
let token = sessionStorage.getItem('lectureloop')
let session, lectures, page = 'lectures', active, draft, quiz, results
let timer, toastTimer, busy = false

const launch = new URLSearchParams(location.hash.slice(1)).get('launch')
if (launch && /^[a-f0-9]{64}$/.test(launch)) {
  token = launch
  sessionStorage.setItem('lectureloop', token)
  history.replaceState(null, '', location.pathname)
}

async function request(path, { method = 'GET', data, video } = {}) {
  const headers = token ? { Authorization: `Bearer ${token}` } : {}
  if (video) headers['Content-Type'] = 'video/mp4'
  else if (data !== undefined) headers['Content-Type'] = 'application/json'
  let response
  try {
    response = await fetch(`/api/${path}`, { method, headers, body: video || (data === undefined ? undefined : JSON.stringify(data)) })
  } catch (error) {
    if (!(error instanceof TypeError)) throw error
    const message = video
      ? 'The video upload lost its connection to LectureLoop. Check that the app is running and try again.'
      : 'LectureLoop could not be reached. Check that the app is running and try again.'
    throw new Error(message, { cause: error })
  }
  const reply = await response.json()
  if (!response.ok) throw new Error(reply.error || 'The request could not be completed.')
  return reply
}

async function identity(role, student) {
  const reply = await request('demo', { method: 'POST', data: { role, student } })
  token = reply.token
  sessionStorage.setItem('lectureloop', token)
  session = await request('session')
}

function toast(message) {
  notice.textContent = message
  notice.hidden = false
  clearTimeout(toastTimer)
  toastTimer = setTimeout(() => { notice.hidden = true }, 6500)
}

const button = (label, action, classes = '', id = '') => `<button type="button" class="button ${classes}" data-action="${action}" data-id="${escape(id)}">${label}</button>`
const pill = status => `<span class="pill ${status}">${names[status]}</span>`
const teacher = () => session.user.role === 'teacher'
const initials = name => name.split(/\s+/).filter(Boolean).slice(0, 2).map(word => word[0].toUpperCase()).join('')

function layout(content) {
  const user = session.user
  return `<div class="layout"><aside class="sidebar">
      <div class="brand"><span class="logo" aria-hidden="true">↻</span>LectureLoop</div>
      <div class="course"><div class="eyebrow">Canvas course</div><b>${escape(user.courseName)}</b></div>
      <nav class="nav" aria-label="Workspace">
        <button type="button" data-action="lectures" ${['lectures','editor','create','quiz'].includes(page) ? 'aria-current="page"' : ''}><span class="nav-mark" aria-hidden="true">▤</span>${teacher() ? 'Lectures' : 'Course quizzes'}</button>
        ${teacher() ? `<button type="button" data-action="report-list" ${['results','report-list'].includes(page) ? 'aria-current="page"' : ''}><span class="nav-mark" aria-hidden="true">▥</span>Results</button>` : ''}
      </nav>
      <div class="profile"><div class="profile-line"><span class="avatar" aria-hidden="true">${escape(initials(user.name))}</span><div><b>${escape(user.name)}</b><small>${teacher() ? 'Instructor' : 'Student'}</small></div></div>
      ${session.demo ? `<label for="identity">Demo role<select id="identity"><option value="teacher" ${teacher() ? 'selected' : ''}>Instructor</option>${session.sampleStudents.map(name => `<option ${user.name === name ? 'selected' : ''}>${escape(name)}</option>`).join('')}</select></label>` : ''}</div>
    </aside><main class="content" id="main"><div class="shell"><div class="topline"><span>${teacher() ? 'Instructor workspace' : 'Student workspace'}</span>${session.demo ? '<span class="demo-tag">Demo course</span>' : ''}</div>${content}</div></main></div>`
}

function hero(title, description, action = '') {
  return `<section class="hero"><div><div class="eyebrow">${escape(session.user.courseName)}</div><h1>${title}</h1><p>${description}</p>${action}</div><div class="hero-art" aria-hidden="true">${'<i></i>'.repeat(8)}</div></section>`
}

function head(title, description = '', back = 'lectures') {
  return `<button type="button" class="text-button" data-action="${back}">← ${back === 'report-list' ? 'All results' : teacher() ? 'All lectures' : 'Course quizzes'}</button><header class="page-head"><h1>${escape(title)}</h1>${description ? `<p class="muted">${escape(description)}</p>` : ''}</header>`
}

function cards(items, report = false) {
  if (!items.length) return `<p class="empty">${report ? 'Publish a quiz to start collecting results.' : teacher() ? 'Create a lecture to get started.' : 'Your instructor hasn’t published any quizzes yet.'}</p>`
  return `<div class="lecture-list">${items.map(item => {
    const published = item.status === 'published'
    const meta = teacher() ? published ? `${item.count} questions per attempt · ${item.submissions} submitted` : `${item.status === 'processing' ? processingLabel(item) : item.status === 'failed' ? 'Open lecture to retry' : 'Ready for editing'}` : `${item.count} questions · 1 attempt`
    const cta = teacher()
      ? report ? button('View results', 'results', 'secondary', item.id) : `${published ? button('Results', 'results', 'secondary', item.id) : ''}${button(published ? 'View lecture' : item.status === 'processing' ? 'View progress' : 'Open draft', 'editor', 'secondary', item.id)}${!published && item.status !== 'processing' ? button('Delete draft', 'delete-draft', 'text-button', item.id) : ''}`
      : button(item.submitted ? 'View score' : 'Open quiz', 'quiz', '', item.id)
    return `<article class="lecture-card"><div class="card-top"><div class="card-title"><span class="lecture-icon" aria-hidden="true">▤</span><div><h3>${escape(item.title)}</h3><p class="lectures-meta">${meta}</p></div></div><div class="actions">${teacher() ? pill(item.status) : item.submitted ? '<span class="pill published">Submitted</span>' : ''}${cta}</div></div>${!teacher() ? `<p class="card-summary">${escape(item.summary)}</p>${sectionList(item.sections)}` : ''}</article>`
  }).join('')}</div>`
}

function dashboard() {
  if (!teacher()) return `${hero('Course quizzes', 'Read each lecture summary and complete the quiz when you’re ready.')}<div class="page-head"><h2>Published lectures</h2></div>${cards(lectures)}`
  if (page === 'report-list') return `${head('Quiz results', 'Review submitted scores by lecture.')}${cards(lectures.filter(item => item.status === 'published'), true)}`
  const submissions = lectures.reduce((sum, item) => sum + item.submissions, 0)
  const percent = submissions ? `${Math.round(100 * lectures.reduce((sum, item) => sum + (item.average ?? 0) * item.submissions / item.count, 0) / submissions)}%` : '—'
  return `${hero('Lecture studio', 'Turn lecture recordings into summaries and randomized quizzes for your Canvas course.', button('+ New lecture', 'create'))}
    <section class="stats" aria-label="Course activity"><div class="stat"><small>Published quizzes</small><strong>${lectures.filter(item => item.status === 'published').length}</strong></div><div class="stat"><small>Submissions</small><strong>${submissions}</strong></div><div class="stat"><small>Average score</small><strong>${percent}</strong></div></section>
    <section><div class="section-title"><h2>Course lectures</h2><small class="muted">${lectures.length} ${lectures.length === 1 ? 'lecture' : 'lectures'}</small></div>${cards(lectures)}</section>`
}

function sourceForm(record) {
  return `<form id="source-form" class="panel" data-id="${escape(record?.id)}">
      ${record ? '<h2>Generate a new draft</h2>' : ''}
      ${session.draftEngine === 'extractive' ? '<p class="stage-note">Local drafting selects summary sentences and creates fill-in-the-blank questions from the source text. The source language is preserved.</p>' : ''}
      <div class="field"><label for="source-title">Lecture title</label><input id="source-title" name="title" required maxlength="150" value="${escape(record?.title)}" placeholder="e.g. Week 3 · Climate feedback loops"></div>
      <div class="twocol"><div class="field"><label for="source">Source</label><select id="source" name="source"><option value="video">Upload an MP4 video</option><option value="transcript">Paste a transcript or lecture notes</option>${record ? '' : '<option value="manual">Write a quiz manually</option>'}</select></div>
      <div class="field" id="language-field"><label for="language">${session.draftEngine === 'extractive' ? 'Source language' : 'Output language'}</label><select id="language" name="language"><option>German</option><option>English</option></select></div></div>
      <div class="field" id="video-field"><label for="video">Lecture video</label><input id="video" name="video" type="file" accept="video/mp4,.mp4" required><small>MP4 with embedded text captions${session.speechEnabled ? ' or an audio track' : ''}. Max 250 MB and two hours.</small></div>
      <div class="field" id="transcript-field" hidden><label for="transcript">Transcript or lecture notes</label><textarea id="transcript" name="text" minlength="40" maxlength="120000" rows="7"></textarea></div>
      <p class="error-box" role="alert" hidden></p><button class="button" id="source-submit" type="submit">Generate summary and quiz</button>
    </form>`
}

function timestamp(start) {
  const hours = Math.floor(start / 3600)
  const mins = String(Math.floor(start / 60) % 60).padStart(2, '0')
  const secs = String(start % 60).padStart(2, '0')
  return `${hours ? `${hours}:` : ''}${mins}:${secs}`
}

function sectionList(sections) {
  if (!sections.length) return ''
  return `<details class="sections"><summary>Section summaries</summary>${sections.map(section => `<div class="section-note"><h3>${section.start === null ? '' : `<small class="timestamp">≈ ${timestamp(section.start)}</small> `}${escape(section.title)}</h3><p class="card-summary">${escape(section.summary)}</p></div>`).join('')}</details>`
}

function editSections() {
  return draft.sections.map((section, index) => `<fieldset class="question" data-section><legend>Section ${index + 1}${section.start === null ? '' : ` · ≈ ${timestamp(section.start)}`}</legend>
    <div class="field"><label for="section-title-${index}">Section title</label><input id="section-title-${index}" data-section-title required maxlength="150" value="${escape(section.title)}"></div>
    <div class="field"><label for="section-summary-${index}">Section summary</label><textarea id="section-summary-${index}" data-section-summary required maxlength="1200" rows="3">${escape(section.summary)}</textarea></div>
    <button type="button" class="text-button" data-action="remove-section" data-id="${index}">Remove section</button></fieldset>`).join('')
}

function planTable(questions, count) {
  const plan = assessmentPlan(questions, count)
  if (!plan.length) return '<p class="muted">Set the quiz length at or below the number of questions to see the distribution.</p>'
  return `<div class="table-wrap"><table><thead><tr><th scope="col">Topic</th><th scope="col">Difficulty</th><th scope="col">In bank</th><th scope="col">Per student</th></tr></thead><tbody>${plan.map(group => `<tr><td>${escape(group.topic)}</td><td>${difficultyLabels[group.difficulty]}</td><td>${group.questions.length}</td><td>${group.take}</td></tr>`).join('')}</tbody></table></div>`
}

function editQuestions() {
  return draft.questions.map((q, index) => `<fieldset class="question" data-question><legend>Question ${index + 1}</legend>
    <div class="twocol"><div class="field"><label for="kind-${index}">Type</label><select id="kind-${index}" data-kind><option value="multiple_choice">Multiple choice</option><option value="true_false" ${q.kind === 'true_false' ? 'selected' : ''}>True or false</option></select></div>
    <div class="field"><label for="difficulty-${index}">Difficulty</label><select id="difficulty-${index}" data-difficulty>${Object.entries(difficultyLabels).map(([value, label]) => `<option value="${value}" ${q.difficulty === value ? 'selected' : ''}>${label}</option>`).join('')}</select></div></div>
    <div class="field"><label for="topic-${index}">Topic</label><input id="topic-${index}" data-topic maxlength="80" value="${escape(q.topic)}" placeholder="e.g. Climate feedbacks"></div>
    <div class="field"><label for="prompt-${index}">Prompt</label><input id="prompt-${index}" data-prompt required maxlength="1000" value="${escape(q.prompt)}"></div>
    ${q.kind === 'true_false' ? `<div class="field"><label for="answer-language-${index}">Answer labels</label><select id="answer-language-${index}" data-answer-language><option value="en" ${!q.options.some(option => ['wahr', 'falsch'].includes(option.toLowerCase())) ? 'selected' : ''}>True / False</option><option value="de" ${q.options.some(option => ['wahr', 'falsch'].includes(option.toLowerCase())) ? 'selected' : ''}>Wahr / Falsch</option></select></div>` : ''}
    <div class="answer-options-head"><div><div class="form-label">Answer options</div><small class="muted">Select the radio button beside the correct answer. Reorder options with the arrows.</small></div>${q.kind === 'multiple_choice' ? button('Shuffle options', 'shuffle-options', 'secondary', index) : ''}</div>
    ${q.options.map((option, opt) => `<div class="option-edit"><input type="radio" aria-label="Mark ${q.kind === 'true_false' ? escape(option) : `option ${opt + 1}`} correct" name="correct-${index}" value="${opt}" ${opt === q.correct ? 'checked' : ''}><input data-option aria-label="Option ${opt + 1}" data-option-index="${opt}" ${q.kind === 'true_false' ? 'readonly' : 'required'} maxlength="500" value="${escape(option)}"><button type="button" class="option-move" data-action="move-option-up" data-id="${index}" data-option-index="${opt}" aria-label="Move option ${opt + 1} up" ${opt === 0 ? 'disabled' : ''}>↑</button><button type="button" class="option-move" data-action="move-option-down" data-id="${index}" data-option-index="${opt}" aria-label="Move option ${opt + 1} down" ${opt === q.options.length - 1 ? 'disabled' : ''}>↓</button></div>`).join('')}
    <div class="field"><label for="explanation-${index}">Answer explanation</label><textarea id="explanation-${index}" data-explanation maxlength="1000" rows="2" placeholder="Explain why the selected answer is correct.">${escape(q.explanation)}</textarea></div>
    <button type="button" class="text-button" data-action="remove-question" data-id="${index}">Remove question</button></fieldset>`).join('')
}

function editor() {
  const source = { captions: 'Embedded captions', 'speech-to-text': 'Speech recognition', transcript: 'Pasted transcript or notes' }[draft.provenance?.source]
  const engine = { extractive: 'Local extractive drafting', model: 'Language model drafting' }[draft.provenance?.engine]
  const provenance = source && engine ? `<p class="stage-note">${source} · ${engine}</p>` : ''
  const header = head(draft.title, draft.status === 'published' ? 'Published quiz' : 'Review the summary, questions and answers before publishing.') + provenance + (['draft', 'failed'].includes(draft.status) ? `<div class="draft-delete">${button('Delete draft', 'delete-draft', 'text-button', draft.id)}</div>` : '')
  if (draft.status === 'processing') return `${header}<section class="panel" aria-labelledby="processing-title">
    <h2 id="processing-title">Lecture progress</h2>
    <p id="processing-stage" class="stage-note" role="status">${processingLabel(draft)}</p>
    <p class="muted">Processing continues if you return to the lecture list. Longer recordings can take several minutes.</p>
    </section>`
  if (draft.status === 'published') return `${header}<section class="panel"><h2>Lecture summary</h2><p class="card-summary">${escape(draft.summary)}</p>${sectionList(draft.sections)}</section><section class="panel"><h2>Question distribution</h2>${planTable(draft.questions, draft.count)}</section><section class="panel"><h2>Question bank</h2><p class="muted">${draft.questions.length} questions in the bank · ${draft.count} per attempt</p><ol class="review-items">${draft.questions.map(q => `<li>${escape(q.prompt)} <small class="muted">— ${escape(q.options[q.correct])}</small>${q.explanation ? `<p class="muted">${escape(q.explanation)}</p>` : ''}</li>`).join('')}</ol><div class="form-actions">${button('View results', 'results', '', draft.id)}${button('Export question bank', 'export-bank', 'secondary')}</div></section>`
  const retry = `<details class="panel"${draft.status === 'failed' ? ' open' : ''}><summary>Generate from a different source</summary>${sourceForm(draft)}</details>`
  return `${header}${draft.error ? `<p class="error-box" role="alert">${escape(draft.error)}</p>` : ''}
    ${draft.status === 'failed' ? retry : ''}
    <form id="edit-form"><section class="panel"><h2>Lecture details</h2><div class="twocol"><div class="field"><label for="edit-title">Title</label><input id="edit-title" name="title" required maxlength="150" value="${escape(draft.title)}"></div>
    <div class="field"><label for="count">Questions per student</label><input id="count" name="count" type="number" min="1" max="${maxQuestions}" required value="${escape(draft.count)}"></div></div>
    <div class="field"><label for="summary">Summary</label><textarea id="summary" name="summary" maxlength="6000" rows="5">${escape(draft.summary)}</textarea></div><div id="summary-sections">${editSections()}</div></section>
    <section class="panel"><h2>Question distribution</h2><p class="muted distribution-note">Every student receives the same number of questions per topic and difficulty group. A group with zero questions per student is excluded.</p><div id="assessment-plan">${planTable(draft.questions, draft.count)}</div></section>
    <section class="panel"><div class="section-title"><h2>Question bank</h2><div class="question-tools"><label for="all-difficulty">Difficulty for all</label><select id="all-difficulty"><option value="">Choose a level</option>${Object.entries(difficultyLabels).map(([value, label]) => `<option value="${value}">${label}</option>`).join('')}</select><button type="button" class="button secondary" data-action="apply-difficulty-all">Apply to all</button>${button('Shuffle all MCQ options', 'shuffle-all-options', 'secondary')}</div></div><div id="questions">${editQuestions()}</div>${button('+ Add question', 'add-question', 'secondary')}</section>
    <p class="error-box" role="alert" hidden></p><div class="form-actions"><button class="button secondary" type="submit" name="status" value="draft">Save draft</button><button class="button" type="submit" name="status" value="published">Publish quiz</button>${button('Export question bank', 'export-bank', 'secondary')}</div>
    </form>${draft.status === 'failed' ? '' : retry}`
}

function attempt() {
  const title = lectures.find(item => item.id === active)?.title || 'Lecture quiz'
  if (quiz.submitted) return `${head(title)}<section class="panel"><h2>Quiz submitted</h2><p class="score">${quiz.score} / ${quiz.count}</p><p class="muted">Submitted ${formatDate(quiz.submitted)}</p></section>`
  return `${head(quiz.title, 'Choose one answer for each question. You can submit once.')}
    <form id="quiz-form" class="panel">${quiz.questions.map((q, index) => `<fieldset class="question"><legend>${index + 1}. ${escape(q.prompt)}</legend>${q.options.map((option, opt) => `<label class="quiz-option"><input type="radio" name="answer-${index}" value="${opt}" required>${escape(option)}</label>`).join('')}</fieldset>`).join('')}
    <p class="error-box" role="alert" hidden></p><button class="button" type="submit">Submit quiz</button></form>`
}

function report() {
  const average = results.attempts.length ? `${Math.round(100 * results.attempts.reduce((sum, row) => sum + row.score, 0) / (results.count * results.attempts.length))}%` : '—'
  return `${head(results.title, 'Quiz results', 'report-list')}<section class="stats" aria-label="Quiz statistics"><div class="stat"><small>Submitted</small><strong>${results.attempts.length}</strong></div><div class="stat"><small>Average score</small><strong>${average}</strong></div><div class="stat"><small>Questions</small><strong>${results.count}</strong></div></section>
    ${results.attempts.length ? `<section class="panel"><div class="section-title"><h2>Student submissions</h2>${button('Download CSV', 'export-results', 'secondary')}</div><div class="table-wrap"><table><thead><tr><th scope="col">Student</th><th scope="col">Score</th><th scope="col">Submitted</th></tr></thead><tbody>${results.attempts.map(row => `<tr><td>${escape(row.name)}</td><td>${row.score} / ${results.count}</td><td>${formatDate(row.submitted)}</td></tr>`).join('')}</tbody></table></div></section>` : '<p class="empty">No students have submitted this quiz yet.</p>'}`
}

function render() {
  clearTimeout(timer)
  if (!session.user) {
    app.innerHTML = '<main class="opening"><h1>LectureLoop</h1><p>Open LectureLoop from your Canvas course to enter your workspace.</p></main>'
    return
  }
  const views = { create: () => `${head('New lecture', 'Upload a video, paste a transcript or start with an empty draft.')}${sourceForm()}`, editor, quiz: attempt, results: report }
  app.innerHTML = layout(views[page] ? views[page]() : dashboard())
  if ((page === 'editor' && draft.status === 'processing') || (page === 'lectures' && lectures.some(item => item.status === 'processing'))) scheduleRefresh()
}

function scheduleRefresh(retrying = false) {
  timer = setTimeout(async () => {
    if (busy) return scheduleRefresh(retrying)
    const view = page, id = active
    try {
      if (view === 'editor') {
        const updated = await request(`lectures/${id}`)
        if (page !== view || active !== id) return
        if (busy) return scheduleRefresh(retrying)
        draft = updated
        if (draft.status !== 'processing') return render()
        const stage = document.querySelector('#processing-stage')
        const label = processingLabel(draft)
        if (stage && stage.textContent !== label) stage.textContent = label
      } else if (view === 'lectures') {
        const updated = await request('lectures')
        if (page !== view) return
        if (busy) return scheduleRefresh(retrying)
        if (JSON.stringify(updated) !== JSON.stringify(lectures)) { lectures = updated; return render() }
      } else return
      scheduleRefresh()
    } catch {
      if (page !== view || active !== id) return
      if (!retrying) {
        const stage = document.querySelector('#processing-stage')
        const message = 'Connection interrupted. Retrying the progress check.'
        if (stage) stage.textContent = message
        else toast(message)
      }
      scheduleRefresh(true)
    }
  }, 3500)
}

async function navigate(next, id) {
  if (next === 'lectures' || next === 'report-list') lectures = await request('lectures')
  if (next === 'editor') draft = await request(`lectures/${id}`)
  if (next === 'results') results = await request(`lectures/${id}/results`)
  if (next === 'quiz') quiz = await request(`lectures/${id}/attempt`, { method: 'POST', data: {} })
  active = id
  page = next
  render()
  window.scrollTo(0, 0)
  const heading = app.querySelector('h1')
  if (heading) { heading.tabIndex = -1; heading.focus({ preventScroll: true }) }
}

function readEditor(form) {
  const { title, summary, count } = form.elements
  return { ...draft, title: title.value, summary: summary.value, count: Number(count.value),
    sections: [...form.querySelectorAll('[data-section]')].map((field, index) => ({
      start: draft.sections[index].start,
      title: field.querySelector('[data-section-title]').value,
      summary: field.querySelector('[data-section-summary]').value
    })),
    questions: [...form.querySelectorAll('[data-question]')].map(field => ({
      prompt: field.querySelector('[data-prompt]').value,
      kind: field.querySelector('[data-kind]').value,
      topic: field.querySelector('[data-topic]').value,
      difficulty: field.querySelector('[data-difficulty]').value,
      explanation: field.querySelector('[data-explanation]').value,
      options: [...field.querySelectorAll('[data-option]')].map(option => option.value),
      correct: Number(field.querySelector('input[type=radio]:checked')?.value ?? -1)
    })) }
}

function refreshPlan(updated) {
  document.querySelector('#assessment-plan').innerHTML = planTable(updated.questions, updated.count)
}

function exportBank() {
  const form = document.querySelector('#edit-form')
  const { title, summary, sections, questions, count, status } = form ? readEditor(form) : draft
  const distribution = assessmentPlan(questions, count).map(group => ({
    topic: group.topic, difficulty: group.difficulty, bankSize: group.questions.length, perStudent: group.take
  }))
  const file = new Blob([JSON.stringify({ version: 1, title, summary, sections, questions, questionsPerStudent: count,
    status, distribution, exportedAt: new Date().toISOString() }, null, 2)], { type: 'application/json' })
  downloadFile(file, `lectureloop-${draft.id}-${status}-bank.json`)
}

function exportResults() {
  const rows = [
    ['Student', 'Score', 'Questions', 'Submitted (UTC)'],
    ...results.attempts.map(row => [row.name, row.score, results.count, new Date(row.submitted).toISOString()])
  ]
  const cells = rows.map(row => row.map(value => {
    let text = String(value)
    // Force potentially executable spreadsheet cells to open as text.
    if (/^[\t\r\n]|^\s*[=+@-]/.test(text)) text = "'" + text
    return '"' + text.replaceAll('"', '""') + '"'
  }).join(','))
  const file = new Blob(['\uFEFF', cells.join('\r\n') + '\r\n'], { type: 'text/csv;charset=utf-8' })
  downloadFile(file, `lectureloop-${active}-results.csv`)
}

function downloadFile(file, filename) {
  const url = URL.createObjectURL(file)
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  document.body.append(link)
  link.click()
  link.remove()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}

app.addEventListener('click', async event => {
  const target = event.target.closest('[data-action]')
  if (!target || busy) return
  const { action, id } = target.dataset
  if (action === 'export-bank') return exportBank()
  if (action === 'export-results') return exportResults()
  if (action === 'delete-draft') {
    if (!window.confirm('Delete this unpublished draft? This action cannot be undone.')) return
    busy = true
    try {
      await request(`lectures/${id}`, { method: 'DELETE' })
      await navigate('lectures')
      toast('Draft deleted.')
    } catch (error) { toast(error.message) } finally { busy = false }
    return
  }
  if (action === 'apply-difficulty-all') {
    const level = document.querySelector('#all-difficulty').value
    if (!level) return toast('Choose a difficulty level first.')
    draft = readEditor(document.querySelector('#edit-form'))
    for (const question of draft.questions) question.difficulty = level
    document.querySelector('#questions').innerHTML = editQuestions()
    refreshPlan(draft)
    document.querySelector('#all-difficulty').focus()
    return
  }
  if (action === 'shuffle-options' || action === 'shuffle-all-options' || action === 'move-option-up' || action === 'move-option-down') {
    const form = document.querySelector('#edit-form')
    draft = readEditor(form)
    const questionIndexes = action === 'shuffle-all-options'
      ? draft.questions.map((question, index) => question.kind === 'multiple_choice' ? index : -1).filter(index => index >= 0)
      : [Number(id)]
    for (const questionIndex of questionIndexes) {
      const question = draft.questions[questionIndex]
      if (!question || question.kind !== 'multiple_choice' && action !== 'move-option-up' && action !== 'move-option-down') continue
      if (action === 'shuffle-options' || action === 'shuffle-all-options') {
        const ordered = question.options.map((value, index) => ({ value, index }))
        for (let i = ordered.length - 1; i > 0; i--) {
          const j = Math.floor(Math.random() * (i + 1))
          ;[ordered[i], ordered[j]] = [ordered[j], ordered[i]]
        }
        question.options = ordered.map(item => item.value)
        question.correct = ordered.findIndex(item => item.index === question.correct)
      } else {
        const optionIndex = Number(target.dataset.optionIndex)
        const adjacent = optionIndex + (action === 'move-option-up' ? -1 : 1)
        if (adjacent < 0 || adjacent >= question.options.length) return
        ;[question.options[optionIndex], question.options[adjacent]] = [question.options[adjacent], question.options[optionIndex]]
        if (question.correct === optionIndex) question.correct = adjacent
        else if (question.correct === adjacent) question.correct = optionIndex
      }
    }
    document.querySelector('#questions').innerHTML = editQuestions()
    if (action === 'move-option-up' || action === 'move-option-down') {
      const movedIndex = Number(target.dataset.optionIndex) + (action === 'move-option-up' ? -1 : 1)
      document.querySelector(`#questions [data-question]:nth-child(${Number(id) + 1}) [data-option-index="${movedIndex}"]`)?.focus()
    }
    return
  }
  if (action === 'remove-section') {
    draft = readEditor(document.querySelector('#edit-form'))
    draft.sections.splice(Number(id), 1)
    const sections = document.querySelector('#summary-sections')
    sections.innerHTML = editSections()
    const next = sections.querySelectorAll('[data-section-title]')[Math.min(Number(id), draft.sections.length - 1)] || document.querySelector('#summary')
    next.focus()
    return
  }
  if (action === 'add-question' || action === 'remove-question') {
    draft = readEditor(document.querySelector('#edit-form'))
    if (action === 'add-question') {
      if (draft.questions.length === maxQuestions) return toast(`A bank can contain up to ${maxQuestions} questions.`)
      draft.questions.push({ kind: 'multiple_choice', prompt: '', options: ['', '', '', ''], correct: 0, difficulty: 'intermediate', topic: '', explanation: '' })
    } else draft.questions.splice(Number(id), 1)
    const container = document.querySelector('#questions')
    container.innerHTML = editQuestions()
    refreshPlan(draft)
    if (action === 'add-question') container.querySelector(`fieldset:last-child [data-prompt]`).focus()
    else container.querySelectorAll('[data-prompt]')[Math.min(Number(id), draft.questions.length - 1)]?.focus()
    return
  }
  busy = true
  try { await navigate(action, id) } catch (error) { toast(error.message) } finally { busy = false }
})

app.addEventListener('input', event => {
  const target = event.target
  if (target.id === 'count' || target.hasAttribute('data-topic')) refreshPlan(readEditor(target.form))
})

app.addEventListener('change', async event => {
  const target = event.target
  if (target.hasAttribute('data-kind') || target.hasAttribute('data-answer-language')) {
    const oldField = target.closest('[data-question]')
    const index = [...target.form.querySelectorAll('[data-question]')].indexOf(oldField)
    draft = readEditor(target.form)
    const question = draft.questions[index]
    if (question.kind === 'true_false') {
      question.options = target.value === 'de' ? ['Wahr', 'Falsch'] : ['True', 'False']
      if (target.hasAttribute('data-kind')) question.correct = 0
    } else {
      question.options = ['', '', '', '']
      question.correct = 0
    }
    const template = document.createElement('template')
    template.innerHTML = editQuestions()
    const next = template.content.children[index]
    oldField.replaceWith(next)
    next.querySelector(target.hasAttribute('data-kind') ? '[data-kind]' : '[data-answer-language]').focus()
  }
  if (target.hasAttribute('data-difficulty')) refreshPlan(readEditor(target.form))
  if (target.id === 'source') {
    const form = target.form
    const video = target.value === 'video', transcript = target.value === 'transcript'
    form.querySelector('#video-field').hidden = !video
    form.querySelector('#transcript-field').hidden = !transcript
    form.querySelector('#language-field').hidden = !video && !transcript
    form.elements.video.required = video
    form.elements.text.required = transcript
    form.querySelector('#source-submit').textContent = video || transcript ? 'Generate summary and quiz' : 'Create a draft'
  }
  if (target.id !== 'identity' || busy) return
  target.disabled = true
  busy = true
  try {
    await identity(target.value === 'teacher' ? 'teacher' : 'student', target.value)
    await navigate('lectures')
  } catch (error) { toast(error.message) } finally { busy = false; target.disabled = false }
})

app.addEventListener('submit', async event => {
  event.preventDefault()
  if (busy) return
  const form = event.target
  const submit = event.submitter
  const feedback = form.querySelector('.error-box')
  if (!feedback) return
  feedback.hidden = true
  busy = true
  if (submit) submit.disabled = true
  try {
    if (form.id === 'source-form') {
      const input = Object.fromEntries(new FormData(form))
      const id = form.dataset.id
      let result
      if (input.source === 'video') {
        if (input.video.size > 250 * 1024 * 1024) throw new Error('Videos can be up to 250 MB.')
        const query = new URLSearchParams({ title: input.title, language: input.language, source: 'video' })
        if (submit) submit.textContent = 'Uploading…'
        result = await request(`lectures${id ? `/${id}/upload` : ''}?${query}`, { method: 'POST', video: input.video })
      } else {
        delete input.video
        result = await request(`lectures${id ? `/${id}/generate` : ''}`, { method: 'POST', data: input })
      }
      await navigate('editor', result.id)
    } else if (form.id === 'edit-form') {
      const status = submit?.value || 'draft'
      await request(`lectures/${active}`, { method: 'PUT', data: { ...readEditor(form), status } })
      await navigate('editor', active)
      toast(status === 'published' ? 'Quiz published to this course.' : 'Draft saved.')
    } else if (form.id === 'quiz-form') {
      const data = new FormData(form)
      const answers = quiz.questions.map((_, index) => Number(data.get(`answer-${index}`)))
      quiz = await request(`lectures/${active}/attempt`, { method: 'POST', data: { answers } })
      render()
    }
  } catch (error) {
    feedback.textContent = error.message
    feedback.hidden = false
  } finally {
    busy = false
    if (submit) {
      submit.disabled = false
      if (submit.textContent === 'Uploading…') submit.textContent = 'Generate summary and quiz'
    }
  }
})

try {
  session = await request('session')
  if (session.demo && !session.user) await identity('teacher')
  if (session.user) lectures = await request('lectures')
  render()
} catch (error) {
  app.innerHTML = `<main class="opening"><h1>LectureLoop</h1><p role="alert">${escape(error.message)}</p></main>`
}
