(function () {
  const $ = (id) => document.getElementById(id);
  const LETTERS = ['A', 'B', 'C', 'D'];
  const JSON_HEADERS = { 'Content-Type': 'application/json' };

  // З головної сторінки приходить лише вибір лекції; ім'я та групу сервер бере з акаунта студента.
  let lecture = null;
  try { lecture = JSON.parse(sessionStorage.getItem('studentData') || 'null'); } catch (e) { /* ігноруємо */ }
  if (!lecture || !lecture.lecture_id) { location.replace('/'); return; }

  let token = '';
  let presenceTimerId = null;
  let total = 0;
  let position = 0;          // номер поточного питання (з нуля), рахує сервер
  let current = null;        // поточне питання {id, text, options}
  let selected = null;       // обраний, але ще не надісланий варіант (A–D)
  let deadline = 0;          // кінець тесту за годинником браузера: Date.now() + залишок від сервера
  let timerId = null;
  let busy = false;
  let finished = false;
  let resultData = null;
  let showMistakesOnly = false;
  let retryFinish = false;   // після збою мережі кнопка «Далі» повторює завершення

  $('lectureTitle').textContent = lecture.lecture_title || '';
  api('/api/student/me')
    .then((me) => { if (me.authenticated) $('studentInfo').textContent = `${me.full_name} · ${me.group_name}`; })
    .catch(() => { /* не критично */ });

  function show(id) {
    ['loading', 'errorBox', 'quiz', 'result'].forEach((name) => { $(name).hidden = name !== id; });
  }

  function fail(message, needLogin = false) {
    stopTimer();
    $('errorText').textContent = message;
    $('loginLink').hidden = !needLogin;
    show('errorBox');
  }

  // ---------- таймер (час завжди рахує сервер, браузер лише показує залишок)
  function syncTimer(remainingSec) { deadline = Date.now() + remainingSec * 1000; }

  function tick() {
    const remaining = Math.max(Math.ceil((deadline - Date.now()) / 1000), 0);
    $('timer').textContent = formatDuration(remaining);
    $('timer').closest('.timer').classList.toggle('low-time', remaining > 0 && remaining <= 60);
    if (remaining === 0) finish();
  }
  function stopTimer() { if (timerId) { clearInterval(timerId); timerId = null; } }

  // ---------- журнал подій браузера (втрата фокусу, копіювання)
  function logEvent(type) {
    if (!token || finished) return;
    fetch(`/api/tests/${token}/events`, {
      method: 'POST', headers: JSON_HEADERS, body: JSON.stringify({ event_type: type }), keepalive: true,
    }).catch(() => { /* журнал не має ламати тест */ });
  }

  // ---------- старт (або продовження незавершеного тесту)
  // ---------- старт (або продовження незавершеного тесту)
  async function begin() {
    show('loading');
    document.querySelector('.narrow').classList.remove('result-mode');
    document.querySelector('main.wrap').classList.remove('result-page');
    finished = false; busy = false; selected = null; resultData = null;
    
    try {
      const data = await api('/api/tests/start', {
        method: 'POST', headers: JSON_HEADERS,
        body: JSON.stringify({ lecture_id: lecture.lecture_id, limit: 10 }),
      });
      
      token = data.token;
      total = data.total;
      position = data.position;
      current = data.question;
      $('lectureTitle').textContent = data.lecture_title;
      syncTimer(data.remaining_sec);
      
      stopTimer(); tick(); timerId = setInterval(tick, 1000);

      // --- БЛОК ПЕРЕВІРКИ ПРИСУТНОСТІ ---
            if (presenceTimerId) clearInterval(presenceTimerId);
      presenceTimerId = setInterval(() => {
        if (finished || !token) return;
        
        // Використовуємо кастомний confirm з таймаутом
        let userResponded = false;
        const timeoutId = setTimeout(() => {
            if (!userResponded) {
                logEvent('presence_missed');
                alert("Час на підтвердження присутності вичерпано!");
            }
        }, 15000);

        // Тут імітація confirm
        const isPresent = window.confirm("Перевірка присутності! Натисніть ОК протягом 15 секунд.");
        userResponded = true;
        clearTimeout(timeoutId);

        logEvent(isPresent ? 'presence_ok' : 'presence_missed');
      }, 180000);
      // ----------------------------------

      if (!current) return finish();     // Якщо питань більше немає
      
      show('quiz');                      // Показуємо екран з питанням
      render();                          // Малюємо питання
      
    } catch (error) {
      fail(error.status === 401 ? 'Щоб пройти тест, увійдіть у кабінет студента.' : error.message,
           error.status === 401);
    }
  }

  // ---------- відображення поточного питання
  function render() {
    $('qMeta').textContent = `Питання ${position + 1} з ${total}`;
    $('qText').textContent = current.text;
    $('progressBar').style.width = `${(position / total) * 100}%`;

    $('options').replaceChildren(...current.options.map((option, i) => {
      const isSelected = selected === option.key;
      return h('button', {
        type: 'button', class: 'option' + (isSelected ? ' selected' : ''),
        role: 'radio', 'aria-checked': isSelected ? 'true' : 'false',
        onclick: () => choose(i),
      }, h('span', { class: 'letter', text: LETTERS[i] }), h('span', { text: option.text }));
    }));

    $('skipBtn').disabled = busy;
    $('nextBtn').disabled = busy || !selected;
    const last = position === total - 1;
    $('nextBtn').replaceChildren(last ? 'Завершити' : 'Далі', icon(last ? 'check' : 'arrow-right'));
  }

  function choose(optionIndex) {
    if (busy || !current) return;
    const option = current.options[optionIndex];
    if (!option) return;
    selected = option.key;
    render();
  }

  // ---------- відповідь на питання: сервер видає наступне
  async function submit(optionKey) {
    if (busy || finished || !current) return;
    busy = true;
    render();
    try {
      const data = await api(`/api/tests/${token}/answer`, {
        method: 'POST', headers: JSON_HEADERS,
        body: JSON.stringify({ question_id: current.id, selected_option: optionKey }),
      });
      position = data.position;
      current = data.question;
      selected = null;
      syncTimer(data.remaining_sec);
      busy = false;
      if (!current) return finish();
      render();
    } catch (error) {
      busy = false;
      if (finished) return;
      if (error.status === 409 || error.status === 404) {
        // Час вийшов - забираємо результат; інакше просто синхронізуємось із сервером.
        return Date.now() >= deadline - 1000 ? finish() : begin();
      }
      alert('Не вдалося надіслати відповідь: ' + error.message + '\nСпробуйте ще раз.');
      render();
    }
  }

  // ---------- завершення
  async function finish() {
    if (finished) return;
    finished = true;
    stopTimer();
    if (presenceTimerId) clearInterval(presenceTimerId); // Зупиняємо перевірку присутності
    
    $('nextBtn').disabled = true;
    $('skipBtn').disabled = true;
    
    try {
      showResult(await api(`/api/tests/${token}/finish`, { method: 'POST' }));
    } catch (error) {
      if (error.status === 404 || error.status === 409) return fail(error.message);
      finished = false;
      $('nextBtn').disabled = false;
      $('nextBtn').replaceChildren('Спробувати ще раз', icon('refresh'));
      retryFinish = true;
      alert('Не вдалося зберегти результат: ' + error.message + '\nНатисніть «Спробувати ще раз».');
    }
  }

  function showResult(data) {
    const grade = Math.max(1, Math.min(12, Math.floor((data.percent * 12) / 100)));
    const unanswered = data.review.filter((item) => !item.selected_option).length;
    const incorrect = data.total - data.score - unanswered;
    resultData = data;
    showMistakesOnly = false;
    $('resultLecture').textContent = $('lectureTitle').textContent;
    $('gradeValue').textContent = grade;
    $('statusPill').replaceChildren(h('span', {
      class: 'result-status ' + (data.passed ? 'passed' : 'failed'),
    }, icon(data.passed ? 'check' : 'x'), data.passed ? 'Складено' : 'Не складено'));
    $('percentSummary').textContent = `${Math.round(data.percent)}%`;
    $('correctCount').textContent = `${data.score} з ${data.total}`;
    $('wrongCount').textContent = incorrect;
    $('unansweredCount').textContent = unanswered;
    $('timeText').textContent = formatDuration(data.duration_sec);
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
      const questionOptions = item.options;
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
  $('nextBtn').addEventListener('click', () => {
    if (retryFinish) { retryFinish = false; finish(); } else if (selected) submit(selected);
  });
  $('skipBtn').addEventListener('click', () => submit(null));
  $('againBtn').addEventListener('click', begin);
  $('allAnswersBtn').addEventListener('click', () => { showMistakesOnly = false; renderResultReview(); });
  $('mistakesBtn').addEventListener('click', () => { showMistakesOnly = true; renderResultReview(); });

  document.addEventListener('keydown', (event) => {
    if ($('quiz').hidden || busy || event.ctrlKey || event.metaKey || event.altKey) return;
    if (['1', '2', '3', '4'].includes(event.key)) choose(Number(event.key) - 1);
    else if (event.key === 'Enter' && selected) submit(selected);
  });

  window.addEventListener('blur', () => logEvent('blur'));
  window.addEventListener('focus', () => logEvent('focus'));
  document.addEventListener('visibilitychange', () => logEvent(document.hidden ? 'hidden' : 'visible'));
  document.addEventListener('copy', () => logEvent('copy'));
  document.addEventListener('paste', () => logEvent('paste'));

  begin();
})();