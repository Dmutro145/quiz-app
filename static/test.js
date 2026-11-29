(function () {
  const $ = (id) => document.getElementById(id);
  const LETTERS = ['A', 'B', 'C', 'D'];

  let student = null;
  try { student = JSON.parse(sessionStorage.getItem('studentData') || 'null'); } catch (e) { /* ігноруємо */ }
  if (!student) { location.replace('/'); return; }

  let token = '';
  let questions = [];
  let answers = {};          // question_id -> початкова літера варіанта (A–D)
  let index = 0;
  let startedAt = 0;
  const TEST_DURATION_SECONDS = 10 * 60;
  let timerId = null;
  let busy = false;
  let elapsedSeconds = 0;
  let resultData = null;
  let showMistakesOnly = false;

  $('studentInfo').textContent = `${student.full_name} · ${student.group_name}`;
  $('lectureTitle').textContent = student.lecture_title;

  function show(id) {
    ['loading', 'errorBox', 'quiz', 'result'].forEach((name) => { $(name).hidden = name !== id; });
  }

  function fail(message) {
    stopTimer();
    $('errorText').textContent = message;
    show('errorBox');
  }

  // ---------- таймер
  function tick() {
    elapsedSeconds = Math.floor((Date.now() - startedAt) / 1000);
    const remaining = Math.max(TEST_DURATION_SECONDS - elapsedSeconds, 0);
    $('timer').textContent = formatDuration(remaining);
    $('timer').closest('.timer').classList.toggle('low-time', remaining > 0 && remaining <= 60);
    if (remaining === 0) {
      stopTimer();
      finish(true);
    }
  }
  function stopTimer() { if (timerId) { clearInterval(timerId); timerId = null; } }

  // ---------- старт
  function load() {
    show('loading');
    document.querySelector('.narrow').classList.remove('result-mode');
    document.querySelector('main.wrap').classList.remove('result-page');
    answers = {}; index = 0; busy = false;
    api(`/api/lectures/${student.lecture_id}/test?limit=10`)
      .then((data) => {
        token = data.token;
        questions = data.questions;
        startedAt = Date.now();
        elapsedSeconds = 0;
        $('timer').closest('.timer').classList.remove('low-time');
        stopTimer(); tick(); timerId = setInterval(tick, 1000);
        show('quiz');
        render();
      })
      .catch((error) => fail(error.message));
  }

  // ---------- відображення
  function render() {
    const q = questions[index];
    const total = questions.length;
    $('qMeta').textContent = `Питання ${index + 1} з ${total}`;
    $('qText').textContent = q.text;
    $('progressBar').style.width = `${(Object.keys(answers).length / total) * 100}%`;

    $('options').replaceChildren(...q.options.map((option, i) => {
      const selected = answers[q.id] === option.key;
      return h('button', {
        type: 'button', class: 'option' + (selected ? ' selected' : ''),
        role: 'radio', 'aria-checked': selected ? 'true' : 'false',
        onclick: () => choose(i),
      }, h('span', { class: 'letter', text: LETTERS[i] }), h('span', { text: option.text }));
    }));

    $('dots').replaceChildren(...questions.map((item, i) => h('button', {
      type: 'button', text: String(i + 1),
      class: 'dot' + (answers[item.id] ? ' answered' : '') + (i === index ? ' current' : ''),
      'aria-label': `Питання ${i + 1}` + (answers[item.id] ? ' (є відповідь)' : ''),
      onclick: () => { index = i; render(); },
    })));

    $('prevBtn').disabled = index === 0;
    setNext(index === total - 1 ? 'Завершити' : 'Далі', index === total - 1 ? 'check' : 'arrow-right');
  }

  function setNext(label, iconName) {
    $('nextBtn').replaceChildren(label, icon(iconName));
  }

  function choose(optionIndex) {
    const q = questions[index];
    const option = q.options[optionIndex];
    if (!option) return;
    answers[q.id] = option.key;
    render();
  }

  function go(delta) {
    const next = index + delta;
    if (next >= 0 && next < questions.length) { index = next; render(); }
  }

  // ---------- завершення
  function finish(fromTimeout = false) {
    if (busy) return;
    const unanswered = questions.length - Object.keys(answers).length;
    if (!fromTimeout && unanswered > 0 && !confirm(`Без відповіді: ${unanswered}. Такі питання зарахуються як неправильні. Завершити тест?`)) return;

    busy = true;
    $('nextBtn').disabled = true;
    $('nextBtn').replaceChildren('Перевірка…');
    stopTimer();

    api('/api/submit_test', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        token,
        full_name: student.full_name,
        group_name: student.group_name,
        duration_sec: Math.min(Math.round((Date.now() - startedAt) / 1000), TEST_DURATION_SECONDS),
        answers: Object.entries(answers).map(([id, key]) => ({ question_id: Number(id), selected_option: key })),
      }),
    })
      .then(showResult)
      .catch((error) => {
        busy = false;
        $('nextBtn').disabled = false;
        setNext('Завершити', 'check');
        if (error.status === 404 || error.status === 409) return fail(error.message);
        alert('Не вдалося зберегти результат: ' + error.message + '\nСпробуйте ще раз.');
      });
  }

  function showResult(data) {
    const grade = Math.max(1, Math.min(12, Math.floor((data.percent * 12) / 100)));
    const unanswered = data.review.filter((item) => !item.selected_option).length;
    const incorrect = data.total - data.score - unanswered;
    resultData = data;
    showMistakesOnly = false;
    $('resultLecture').textContent = student.lecture_title;
    $('gradeValue').textContent = grade;
    $('statusPill').replaceChildren(h('span', {
      class: 'result-status ' + (data.passed ? 'passed' : 'failed'),
    }, icon(data.passed ? 'check' : 'x'), data.passed ? 'Складено' : 'Не складено'));
    $('percentSummary').textContent = `${Math.round(data.percent)}%`;
    $('correctCount').textContent = `${data.score} з ${data.total}`;
    $('wrongCount').textContent = incorrect;
    $('unansweredCount').textContent = unanswered;
    $('timeText').textContent = formatDuration(Math.min(elapsedSeconds, TEST_DURATION_SECONDS));
    $('allCount').textContent = data.total;
    $('mistakeCount').textContent = incorrect + unanswered;
    document.querySelector('.narrow').classList.add('result-mode');
    document.querySelector('main.wrap').classList.add('result-page');
    show('result');
    renderResultReview();

    window.scrollTo({ top: 0, behavior: 'smooth' });
  }

  function renderResultReview() {
    const review = resultData.review;
    const visibleReview = showMistakesOnly
      ? review.filter((item) => !item.is_correct)
      : review;

    $('allAnswersBtn').classList.toggle('active', !showMistakesOnly);
    $('mistakesBtn').classList.toggle('active', showMistakesOnly);
    $('allAnswersBtn').setAttribute('aria-pressed', String(!showMistakesOnly));
    $('mistakesBtn').setAttribute('aria-pressed', String(showMistakesOnly));
    $('resultDots').replaceChildren(...review.map((item, i) => h('button', {
      type: 'button',
      text: String(i + 1),
      class: 'result-dot ' + (item.is_correct ? 'correct' : item.selected_option ? 'wrong' : 'unanswered'),
      'aria-label': `Питання ${i + 1}: ${item.is_correct ? 'правильно' : item.selected_option ? 'неправильно' : 'без відповіді'}`,
      onclick: () => {
        if (showMistakesOnly && item.is_correct) {
          showMistakesOnly = false;
          renderResultReview();
        }
        document.getElementById(`review-${i}`).scrollIntoView({ behavior: 'smooth', block: 'start' });
      },
    })));

    $('review').replaceChildren(...(visibleReview.length ? visibleReview.map((item) => {
      const i = review.indexOf(item);
      const isUnanswered = !item.selected_option;
      const stateLabel = item.is_correct ? 'Правильно' : isUnanswered ? 'Без відповіді' : 'Неправильно';
      const stateClass = item.is_correct ? 'correct' : isUnanswered ? 'unanswered' : 'wrong';
      const questionOptions = questions.find((question) => question.id === item.question_id).options;
      return h('article', {
        id: `review-${i}`,
        class: 'review-item ' + stateClass,
      },
        h('div', { class: 'review-question-header' },
          h('span', { class: 'review-index', text: `Питання ${i + 1} з ${review.length}` }),
          h('span', { class: `review-status ${stateClass}` },
            item.is_correct ? icon('check') : isUnanswered ? '—' : icon('x'),
            stateLabel,
          ),
        ),
        h('h3', { class: 'q', text: item.text }),
        h('div', { class: 'review-options' },
          ...questionOptions.map((option, optionIndex) => {
            const isCorrect = option.key === item.correct_option;
            const isSelected = option.key === item.selected_option;
            const className = 'review-option' + (isCorrect ? ' correct' : '')
              + (isSelected && !isCorrect ? ' selected-wrong' : '');
            const label = isSelected && isCorrect ? 'Ваша відповідь · правильно'
              : isSelected ? 'Ваша відповідь'
                : isCorrect ? 'Правильна відповідь' : '';
            return h('div', { class: className },
              h('span', { class: 'review-letter', text: LETTERS[optionIndex] }),
              h('span', { class: 'review-option-text', text: option.text }),
              label ? h('span', { class: 'review-option-label' },
                isCorrect ? icon('check') : icon('x'), label,
              ) : null,
            );
          }),
        ),
      );
    }) : [h('p', { class: 'review-empty', text: 'Немає помилок — чудова робота!' })]));
  }

  // ---------- події
  $('prevBtn').addEventListener('click', () => go(-1));
  $('nextBtn').addEventListener('click', () => (index === questions.length - 1 ? finish(false) : go(1)));
  $('againBtn').addEventListener('click', load);
  $('allAnswersBtn').addEventListener('click', () => { showMistakesOnly = false; renderResultReview(); });
  $('mistakesBtn').addEventListener('click', () => { showMistakesOnly = true; renderResultReview(); });

  document.addEventListener('keydown', (event) => {
    if ($('quiz').hidden || busy || event.ctrlKey || event.metaKey || event.altKey) return;
    if (['1', '2', '3', '4'].includes(event.key)) choose(Number(event.key) - 1);
    else if (event.key === 'ArrowRight') go(1);
    else if (event.key === 'ArrowLeft') go(-1);
  });

  load();
})();
