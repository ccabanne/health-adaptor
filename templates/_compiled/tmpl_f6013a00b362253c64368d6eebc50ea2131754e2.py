from jinja2.runtime import LoopContext, Macro, Markup, Namespace, TemplateNotFound, TemplateReference, TemplateRuntimeError, Undefined, escape, identity, internalcode, markup_join, missing, str_join
name = 'index.html'

def root(context, missing=missing):
    resolve = context.resolve_or_missing
    undefined = environment.undefined
    concat = environment.concat
    cond_expr_undefined = Undefined
    if 0: yield None
    parent_template = None
    pass
    parent_template = environment.get_template('base.html', 'index.html')
    for name, parent_block in parent_template.blocks.items():
        context.blocks.setdefault(name, []).append(parent_block)
    yield from parent_template.root_render_func(context)

def block_title(context, missing=missing):
    resolve = context.resolve_or_missing
    undefined = environment.undefined
    concat = environment.concat
    cond_expr_undefined = Undefined
    if 0: yield None
    _block_vars = {}
    l_0_date_str = resolve('date_str')
    pass
    yield 'Daily Reflection — '
    yield escape((undefined(name='date_str') if l_0_date_str is missing else l_0_date_str))

def block_content(context, missing=missing):
    resolve = context.resolve_or_missing
    undefined = environment.undefined
    concat = environment.concat
    cond_expr_undefined = Undefined
    if 0: yield None
    _block_vars = {}
    l_0_email = resolve('email')
    l_0_date_str = resolve('date_str')
    l_0_csrf_token = resolve('csrf_token')
    l_0_already_logged = resolve('already_logged')
    l_0_warnings = resolve('warnings')
    l_0_errors = resolve('errors')
    l_0_sleep_autofilled = resolve('sleep_autofilled')
    l_0_hrv_autofilled = resolve('hrv_autofilled')
    l_0_extra_metrics_count = resolve('extra_metrics_count')
    l_0_extra_metrics = resolve('extra_metrics')
    l_0_form_values = resolve('form_values')
    l_0_range = resolve('range')
    l_0_symptom_options = resolve('symptom_options')
    try:
        t_1 = environment.filters['string']
    except KeyError:
        @internalcode
        def t_1(*unused):
            raise TemplateRuntimeError("No filter named 'string' found.")
    pass
    yield '\n<header class="card title-card">\n  <div class="title-card-header">\n    <h1 id="form-heading">Daily Reflection</h1>\n  </div>\n  <hr class="title-divider">\n  <div class="account-row">\n    <span class="account-meta">'
    yield escape((undefined(name='email') if l_0_email is missing else l_0_email))
    yield ' &middot; '
    yield escape((undefined(name='date_str') if l_0_date_str is missing else l_0_date_str))
    yield '</span>\n    <div style="display:flex;align-items:center;gap:0.25rem;">\n      <a href="/insights" class="btn btn-text">Insights</a>\n      <form method="POST" action="/auth/logout">\n        <input type="hidden" name="csrf_token" value="'
    yield escape((undefined(name='csrf_token') if l_0_csrf_token is missing else l_0_csrf_token))
    yield '">\n        <button type="submit" class="btn btn-text">Sign out</button>\n      </form>\n    </div>\n  </div>\n  <hr class="title-divider">\n  <p class="required-note">* Indicates required question</p>\n</header>\n\n'
    if (undefined(name='already_logged') if l_0_already_logged is missing else l_0_already_logged):
        pass
        yield '\n<div class="banner banner-warn" role="status">\n  <p><strong>Already logged:</strong> Today\'s date ('
        yield escape((undefined(name='date_str') if l_0_date_str is missing else l_0_date_str))
        yield ') already appears in your Google Sheet. Submitting again will append another row.</p>\n</div>\n'
    yield '\n\n'
    if (undefined(name='warnings') if l_0_warnings is missing else l_0_warnings):
        pass
        yield '\n<div class="banner banner-warn" role="status">\n  <ul>\n    '
        for l_1_warning in (undefined(name='warnings') if l_0_warnings is missing else l_0_warnings):
            _loop_vars = {}
            pass
            yield '\n    <li>'
            yield escape(l_1_warning)
            yield '</li>\n    '
        l_1_warning = missing
        yield '\n  </ul>\n</div>\n'
    yield '\n\n'
    if (undefined(name='errors') if l_0_errors is missing else l_0_errors):
        pass
        yield '\n<div class="banner banner-error" role="alert" id="error-summary" tabindex="-1">\n  <p><strong>Please fix the following before submitting:</strong></p>\n  <ul>\n    '
        for (l_1_field_name, l_1_message) in context.call(environment.getattr((undefined(name='errors') if l_0_errors is missing else l_0_errors), 'items'), _block_vars=_block_vars):
            _loop_vars = {}
            pass
            yield '\n    <li>'
            yield escape(l_1_message)
            yield '</li>\n    '
        l_1_field_name = l_1_message = missing
        yield '\n  </ul>\n</div>\n'
    yield '\n\n<section class="card biometrics-card" aria-label="Biometrics status">\n  <div class="status-row">\n    <div class="badges">\n      '
    if (undefined(name='sleep_autofilled') if l_0_sleep_autofilled is missing else l_0_sleep_autofilled):
        pass
        yield '\n      <span class="badge badge-auto"><span aria-hidden="true">✓</span> Sleep auto-filled</span>\n      '
    else:
        pass
        yield '\n      <span class="badge badge-manual"><span aria-hidden="true">✎</span> Sleep manual</span>\n      '
    yield '\n\n      '
    if (undefined(name='hrv_autofilled') if l_0_hrv_autofilled is missing else l_0_hrv_autofilled):
        pass
        yield '\n      <span class="badge badge-auto"><span aria-hidden="true">✓</span> HRV auto-filled</span>\n      '
    else:
        pass
        yield '\n      <span class="badge badge-manual"><span aria-hidden="true">✎</span> HRV manual</span>\n      '
    yield '\n    </div>\n    <a href="/" class="btn btn-secondary">Refresh Biometrics</a>\n  </div>\n  '
    if (undefined(name='extra_metrics_count') if l_0_extra_metrics_count is missing else l_0_extra_metrics_count):
        pass
        yield '\n  <details class="extra-metrics-details">\n    <summary>Sheet-only biometrics captured ('
        yield escape((undefined(name='extra_metrics_count') if l_0_extra_metrics_count is missing else l_0_extra_metrics_count))
        yield ')</summary>\n    <dl class="extra-metrics-grid">\n      '
        for (l_1_key, l_1_val) in context.call(environment.getattr((undefined(name='extra_metrics') if l_0_extra_metrics is missing else l_0_extra_metrics), 'items'), _block_vars=_block_vars):
            l_1_extra_metric_labels = resolve('extra_metric_labels')
            _loop_vars = {}
            pass
            yield '\n      '
            if l_1_val:
                pass
                yield '\n      <div>\n        <dt>'
                yield escape(environment.getitem((undefined(name='extra_metric_labels') if l_1_extra_metric_labels is missing else l_1_extra_metric_labels), l_1_key))
                yield '</dt>\n        <dd>'
                yield escape(l_1_val)
                yield '</dd>\n      </div>\n      '
            yield '\n      '
        l_1_key = l_1_val = l_1_extra_metric_labels = missing
        yield '\n    </dl>\n  </details>\n  '
    yield '\n</section>\n\n<form id="reflection-form" method="POST" action="/submit" aria-labelledby="form-heading" data-has-server-errors="'
    yield escape(('1' if (undefined(name='errors') if l_0_errors is missing else l_0_errors) else '0'))
    yield '">\n  <input type="hidden" name="csrf_token" value="'
    yield escape((undefined(name='csrf_token') if l_0_csrf_token is missing else l_0_csrf_token))
    yield '">\n  '
    for (l_1_key, l_1_val) in context.call(environment.getattr((undefined(name='extra_metrics') if l_0_extra_metrics is missing else l_0_extra_metrics), 'items'), _block_vars=_block_vars):
        _loop_vars = {}
        pass
        yield '\n  <input type="hidden" name="'
        yield escape(l_1_key)
        yield '" value="'
        yield escape(l_1_val)
        yield '">\n  '
    l_1_key = l_1_val = missing
    yield '\n\n  <!-- 1. Date -->\n  <div class="card">\n    <div class="q-card-inner">\n      <label class="q-title" for="date">Date <span class="req-star" aria-hidden="true">*</span></label>\n      <input\n        type="date"\n        id="date"\n        name="date"\n        value="'
    yield escape(environment.getattr((undefined(name='form_values') if l_0_form_values is missing else l_0_form_values), 'date'))
    yield '"\n        required\n        aria-invalid="'
    yield escape(('true' if context.call(environment.getattr((undefined(name='errors') if l_0_errors is missing else l_0_errors), 'get'), 'date', _block_vars=_block_vars) else 'false'))
    yield '"\n        data-error="date-error"\n      >\n      <div id="date-error" class="error-msg'
    if context.call(environment.getattr((undefined(name='errors') if l_0_errors is missing else l_0_errors), 'get'), 'date', _block_vars=_block_vars):
        pass
        yield ' server-error'
    yield '">\n        <span role="img" aria-label="Error">✕</span> '
    yield escape(context.call(environment.getattr((undefined(name='errors') if l_0_errors is missing else l_0_errors), 'get'), 'date', 'Enter a valid date.', _block_vars=_block_vars))
    yield '\n      </div>\n    </div>\n  </div>\n\n  <!-- 2. To Bed (last night) -->\n  <div class="card">\n    <div class="q-card-inner">\n      <label class="q-title" for="bedtime">To Bed (last night) <span class="req-star" aria-hidden="true">*</span></label>\n      <span id="bedtime-hint" class="q-desc">When did you start trying to sleep last night.</span>\n      <input\n        type="time"\n        id="bedtime"\n        name="bedtime"\n        value="'
    yield escape(environment.getattr((undefined(name='form_values') if l_0_form_values is missing else l_0_form_values), 'bedtime'))
    yield '"\n        required\n        aria-describedby="bedtime-hint"\n        aria-invalid="'
    yield escape(('true' if context.call(environment.getattr((undefined(name='errors') if l_0_errors is missing else l_0_errors), 'get'), 'bedtime', _block_vars=_block_vars) else 'false'))
    yield '"\n        data-error="bedtime-error"\n      >\n      <div id="bedtime-error" class="error-msg'
    if context.call(environment.getattr((undefined(name='errors') if l_0_errors is missing else l_0_errors), 'get'), 'bedtime', _block_vars=_block_vars):
        pass
        yield ' server-error'
    yield '">\n        <span role="img" aria-label="Error">✕</span> '
    yield escape(context.call(environment.getattr((undefined(name='errors') if l_0_errors is missing else l_0_errors), 'get'), 'bedtime', 'Enter the time you went to bed.', _block_vars=_block_vars))
    yield '\n      </div>\n    </div>\n  </div>\n\n  <!-- 3. Out of Bed -->\n  <div class="card">\n    <div class="q-card-inner">\n      <label class="q-title" for="wake_time">Out of Bed <span class="req-star" aria-hidden="true">*</span></label>\n      <span id="wake-hint" class="q-desc">When did you get out of bed for the last time last night.</span>\n      <input\n        type="time"\n        id="wake_time"\n        name="wake_time"\n        value="'
    yield escape(environment.getattr((undefined(name='form_values') if l_0_form_values is missing else l_0_form_values), 'wake_time'))
    yield '"\n        required\n        aria-describedby="wake-hint"\n        aria-invalid="'
    yield escape(('true' if context.call(environment.getattr((undefined(name='errors') if l_0_errors is missing else l_0_errors), 'get'), 'wake_time', _block_vars=_block_vars) else 'false'))
    yield '"\n        data-error="wake-error"\n      >\n      <div id="wake-error" class="error-msg'
    if context.call(environment.getattr((undefined(name='errors') if l_0_errors is missing else l_0_errors), 'get'), 'wake_time', _block_vars=_block_vars):
        pass
        yield ' server-error'
    yield '">\n        <span role="img" aria-label="Error">✕</span> '
    yield escape(context.call(environment.getattr((undefined(name='errors') if l_0_errors is missing else l_0_errors), 'get'), 'wake_time', 'Enter the time you got out of bed.', _block_vars=_block_vars))
    yield '\n      </div>\n    </div>\n  </div>\n\n  <!-- 4. Sleep Hrs -->\n  <div class="card">\n    <div class="q-card-inner">\n      <label class="q-title" for="hours_slept">Sleep Hrs <span class="req-star" aria-hidden="true">*</span></label>\n      <span id="hours-hint" class="q-desc">What is your best estimate of the number of hours you actually slept.</span>\n      <input\n        type="number"\n        id="hours_slept"\n        name="hours_slept"\n        value="'
    yield escape(environment.getattr((undefined(name='form_values') if l_0_form_values is missing else l_0_form_values), 'hours_slept'))
    yield '"\n        placeholder="Your answer"\n        step="0.01"\n        min="0"\n        max="24"\n        inputmode="decimal"\n        enterkeyhint="next"\n        required\n        aria-describedby="hours-hint"\n        aria-invalid="'
    yield escape(('true' if context.call(environment.getattr((undefined(name='errors') if l_0_errors is missing else l_0_errors), 'get'), 'hours_slept', _block_vars=_block_vars) else 'false'))
    yield '"\n        data-error="hours-error"\n      >\n      <div id="hours-error" class="error-msg'
    if context.call(environment.getattr((undefined(name='errors') if l_0_errors is missing else l_0_errors), 'get'), 'hours_slept', _block_vars=_block_vars):
        pass
        yield ' server-error'
    yield '">\n        <span role="img" aria-label="Error">✕</span> '
    yield escape(context.call(environment.getattr((undefined(name='errors') if l_0_errors is missing else l_0_errors), 'get'), 'hours_slept', 'Enter a number between 0 and 24.', _block_vars=_block_vars))
    yield '\n      </div>\n    </div>\n  </div>\n\n  <!-- 5. HRV -->\n  <div class="card">\n    <div class="q-card-inner">\n      <label class="q-title" for="hrv_ms">HRV</label>\n      <input\n        type="number"\n        id="hrv_ms"\n        name="hrv_ms"\n        value="'
    yield escape(environment.getattr((undefined(name='form_values') if l_0_form_values is missing else l_0_form_values), 'hrv_ms'))
    yield '"\n        placeholder="Your answer"\n        step="0.1"\n        min="0"\n        max="500"\n        inputmode="decimal"\n        enterkeyhint="next"\n        aria-invalid="'
    yield escape(('true' if context.call(environment.getattr((undefined(name='errors') if l_0_errors is missing else l_0_errors), 'get'), 'hrv_ms', _block_vars=_block_vars) else 'false'))
    yield '"\n        data-error="hrv-error"\n      >\n      <div id="hrv-error" class="error-msg'
    if context.call(environment.getattr((undefined(name='errors') if l_0_errors is missing else l_0_errors), 'get'), 'hrv_ms', _block_vars=_block_vars):
        pass
        yield ' server-error'
    yield '">\n        <span role="img" aria-label="Error">✕</span> '
    yield escape(context.call(environment.getattr((undefined(name='errors') if l_0_errors is missing else l_0_errors), 'get'), 'hrv_ms', 'Enter a value between 0 and 500.', _block_vars=_block_vars))
    yield '\n      </div>\n    </div>\n  </div>\n\n  <!-- 6. Anxiety -->\n  <div class="card">\n    <fieldset aria-describedby="anxiety-error">\n      <legend class="q-title">Anxiety <span class="req-star" aria-hidden="true">*</span></legend>\n      <div class="scale-ref" aria-hidden="true">\n        <div class="scale-ref-title">ANXIETY</div>\n        <div class="scale-ref-bar grad-anxiety">\n          <div class="scale-ref-end">\n            <strong>WORRY FREE</strong>\n            Absolutely no anxiety, not even typical every day worry\n          </div>\n          <div class="scale-ref-end right">\n            <strong>FEARFUL</strong>\n            Panic, fear, terror, extreme anxiety\n          </div>\n        </div>\n        <div class="scale-ref-ticks ticks-6">\n          <span>0</span>\n          <span class="baseline">1</span>\n          <span class="baseline">2</span>\n          <span>3</span>\n          <span>4</span>\n          <span>5</span>\n        </div>\n      </div>\n      <div class="radio-scale scale-6">\n        '
    for l_1_n in context.call((undefined(name='range') if l_0_range is missing else l_0_range), 0, 6, _block_vars=_block_vars):
        _loop_vars = {}
        pass
        yield '\n        <div class="radio-option">\n          <label for="anxiety-'
        yield escape(l_1_n)
        yield '">\n            <span>'
        yield escape(l_1_n)
        yield '</span>\n            <input\n              type="radio"\n              id="anxiety-'
        yield escape(l_1_n)
        yield '"\n              name="anxiety"\n              value="'
        yield escape(l_1_n)
        yield '"\n              '
        if (environment.getattr((undefined(name='form_values') if l_0_form_values is missing else l_0_form_values), 'anxiety') == t_1(l_1_n)):
            pass
            yield 'checked'
        yield '\n              '
        if (l_1_n == 0):
            pass
            yield 'required'
        yield '\n            >\n          </label>\n        </div>\n        '
    l_1_n = missing
    yield '\n      </div>\n      <div id="anxiety-error" class="error-msg'
    if context.call(environment.getattr((undefined(name='errors') if l_0_errors is missing else l_0_errors), 'get'), 'anxiety', _block_vars=_block_vars):
        pass
        yield ' server-error'
    yield '">\n        <span role="img" aria-label="Error">✕</span> '
    yield escape(context.call(environment.getattr((undefined(name='errors') if l_0_errors is missing else l_0_errors), 'get'), 'anxiety', 'Select a rating from 0 to 5.', _block_vars=_block_vars))
    yield '\n      </div>\n    </fieldset>\n  </div>\n\n  <!-- 7. Sensitivity -->\n  <div class="card">\n    <fieldset aria-describedby="sensitivity-error">\n      <legend class="q-title">Sensitivity <span class="req-star" aria-hidden="true">*</span></legend>\n      <div class="scale-ref" aria-hidden="true">\n        <div class="scale-ref-title">SENSITIVITY / IRRITABILITY</div>\n        <div class="scale-ref-bar grad-sensitivity">\n          <div class="scale-ref-end">\n            <strong>UNAFFECTED BY OTHERS</strong>\n            What others think or say about me or how they act has no effect\n          </div>\n          <div class="scale-ref-end right">\n            <strong>EXTREME SENSITIVITY OR IRRITABILITY</strong>\n            Extreme reactivity to others\n          </div>\n        </div>\n        <div class="scale-ref-ticks ticks-6">\n          <span>0</span>\n          <span class="baseline">1</span>\n          <span class="baseline">2</span>\n          <span>3</span>\n          <span>4</span>\n          <span>5</span>\n        </div>\n      </div>\n      <div class="radio-scale scale-6">\n        '
    for l_1_n in context.call((undefined(name='range') if l_0_range is missing else l_0_range), 0, 6, _block_vars=_block_vars):
        _loop_vars = {}
        pass
        yield '\n        <div class="radio-option">\n          <label for="sensitivity-'
        yield escape(l_1_n)
        yield '">\n            <span>'
        yield escape(l_1_n)
        yield '</span>\n            <input\n              type="radio"\n              id="sensitivity-'
        yield escape(l_1_n)
        yield '"\n              name="sensitivity"\n              value="'
        yield escape(l_1_n)
        yield '"\n              '
        if (environment.getattr((undefined(name='form_values') if l_0_form_values is missing else l_0_form_values), 'sensitivity') == t_1(l_1_n)):
            pass
            yield 'checked'
        yield '\n              '
        if (l_1_n == 0):
            pass
            yield 'required'
        yield '\n            >\n          </label>\n        </div>\n        '
    l_1_n = missing
    yield '\n      </div>\n      <div id="sensitivity-error" class="error-msg'
    if context.call(environment.getattr((undefined(name='errors') if l_0_errors is missing else l_0_errors), 'get'), 'sensitivity', _block_vars=_block_vars):
        pass
        yield ' server-error'
    yield '">\n        <span role="img" aria-label="Error">✕</span> '
    yield escape(context.call(environment.getattr((undefined(name='errors') if l_0_errors is missing else l_0_errors), 'get'), 'sensitivity', 'Select a rating from 0 to 5.', _block_vars=_block_vars))
    yield '\n      </div>\n    </fieldset>\n  </div>\n\n  <!-- 8. Outlook -->\n  <div class="card">\n    <fieldset aria-describedby="outlook-error">\n      <legend class="q-title">Outlook <span class="req-star" aria-hidden="true">*</span></legend>\n      <div class="scale-ref" aria-hidden="true">\n        <div class="scale-ref-title">OUTLOOK</div>\n        <div class="scale-ref-bar grad-outlook">\n          <div class="scale-ref-end light-text">\n            <strong>PESSIMISTIC</strong>\n            Hopeless, deeply pessimistic, sad, depressed\n          </div>\n          <div class="scale-ref-end right">\n            <strong>OPTIMISTIC</strong>\n            Exuberant optimism, happiness, feeling invincible\n          </div>\n        </div>\n        <div class="scale-ref-ticks ticks-11">\n          <span>0</span>\n          <span></span>\n          <span></span>\n          <span></span>\n          <span class="baseline">4</span>\n          <span class="baseline">5</span>\n          <span class="baseline">6</span>\n          <span></span>\n          <span></span>\n          <span></span>\n          <span>10</span>\n        </div>\n      </div>\n      <div class="radio-scale scale-11">\n        '
    for l_1_n in context.call((undefined(name='range') if l_0_range is missing else l_0_range), 0, 11, _block_vars=_block_vars):
        _loop_vars = {}
        pass
        yield '\n        <div class="radio-option">\n          <label for="outlook-'
        yield escape(l_1_n)
        yield '">\n            <span>'
        yield escape(l_1_n)
        yield '</span>\n            <input\n              type="radio"\n              id="outlook-'
        yield escape(l_1_n)
        yield '"\n              name="outlook"\n              value="'
        yield escape(l_1_n)
        yield '"\n              '
        if (environment.getattr((undefined(name='form_values') if l_0_form_values is missing else l_0_form_values), 'outlook') == t_1(l_1_n)):
            pass
            yield 'checked'
        yield '\n              '
        if (l_1_n == 0):
            pass
            yield 'required'
        yield '\n            >\n          </label>\n        </div>\n        '
    l_1_n = missing
    yield '\n      </div>\n      <div id="outlook-error" class="error-msg'
    if context.call(environment.getattr((undefined(name='errors') if l_0_errors is missing else l_0_errors), 'get'), 'outlook', _block_vars=_block_vars):
        pass
        yield ' server-error'
    yield '">\n        <span role="img" aria-label="Error">✕</span> '
    yield escape(context.call(environment.getattr((undefined(name='errors') if l_0_errors is missing else l_0_errors), 'get'), 'outlook', 'Select a rating from 0 to 10.', _block_vars=_block_vars))
    yield '\n      </div>\n    </fieldset>\n  </div>\n\n  <!-- 9. Mental Speed or Decisiveness -->\n  <div class="card">\n    <fieldset aria-describedby="mental-speed-error">\n      <legend class="q-title">Mental Speed or Decisiveness <span class="req-star" aria-hidden="true">*</span></legend>\n      <div class="scale-ref" aria-hidden="true">\n        <div class="scale-ref-title">MENTAL SPEED OR DECISIVENESS</div>\n        <div class="scale-ref-bar grad-speed">\n          <div class="scale-ref-end light-text">\n            <strong>SLOW</strong>\n            Tired, unable to make decisions, sluggish thought, flat emotions\n          </div>\n          <div class="scale-ref-end right">\n            <strong>QUICK</strong>\n            Energetic, rapid thoughts, quick or impulsive decisions, intense emotions\n          </div>\n        </div>\n        <div class="scale-ref-ticks ticks-11">\n          <span>0</span>\n          <span></span>\n          <span></span>\n          <span></span>\n          <span class="baseline">4</span>\n          <span class="baseline">5</span>\n          <span class="baseline">6</span>\n          <span></span>\n          <span></span>\n          <span></span>\n          <span>10</span>\n        </div>\n      </div>\n      <div class="radio-scale scale-11">\n        '
    for l_1_n in context.call((undefined(name='range') if l_0_range is missing else l_0_range), 0, 11, _block_vars=_block_vars):
        _loop_vars = {}
        pass
        yield '\n        <div class="radio-option">\n          <label for="mental-speed-'
        yield escape(l_1_n)
        yield '">\n            <span>'
        yield escape(l_1_n)
        yield '</span>\n            <input\n              type="radio"\n              id="mental-speed-'
        yield escape(l_1_n)
        yield '"\n              name="mental_speed"\n              value="'
        yield escape(l_1_n)
        yield '"\n              '
        if (environment.getattr((undefined(name='form_values') if l_0_form_values is missing else l_0_form_values), 'mental_speed') == t_1(l_1_n)):
            pass
            yield 'checked'
        yield '\n              '
        if (l_1_n == 0):
            pass
            yield 'required'
        yield '\n            >\n          </label>\n        </div>\n        '
    l_1_n = missing
    yield '\n      </div>\n      <div id="mental-speed-error" class="error-msg'
    if context.call(environment.getattr((undefined(name='errors') if l_0_errors is missing else l_0_errors), 'get'), 'mental_speed', _block_vars=_block_vars):
        pass
        yield ' server-error'
    yield '">\n        <span role="img" aria-label="Error">✕</span> '
    yield escape(context.call(environment.getattr((undefined(name='errors') if l_0_errors is missing else l_0_errors), 'get'), 'mental_speed', 'Select a rating from 0 to 10.', _block_vars=_block_vars))
    yield '\n      </div>\n    </fieldset>\n  </div>\n\n  <!-- 10. Symptoms -->\n  <div class="card">\n    <fieldset>\n      <legend class="q-title">Symptoms</legend>\n      <div class="checkbox-list">\n        '
    l_1_loop = missing
    for l_1_symptom, l_1_loop in LoopContext((undefined(name='symptom_options') if l_0_symptom_options is missing else l_0_symptom_options), undefined):
        _loop_vars = {}
        pass
        yield '\n        <div class="checkbox-item">\n          <input\n            type="checkbox"\n            id="symptom-'
        yield escape(environment.getattr(l_1_loop, 'index'))
        yield '"\n            name="symptoms"\n            value="'
        yield escape(l_1_symptom)
        yield '"\n            '
        if (l_1_symptom in environment.getattr((undefined(name='form_values') if l_0_form_values is missing else l_0_form_values), 'symptoms')):
            pass
            yield 'checked'
        yield '\n          >\n          <label for="symptom-'
        yield escape(environment.getattr(l_1_loop, 'index'))
        yield '">'
        yield escape(l_1_symptom)
        yield '</label>\n        </div>\n        '
    l_1_loop = l_1_symptom = missing
    yield '\n      </div>\n      <div class="other-row">\n        <label for="symptoms_other">Other:</label>\n        <input\n          type="text"\n          id="symptoms_other"\n          name="symptoms_other"\n          value="'
    yield escape(environment.getattr((undefined(name='form_values') if l_0_form_values is missing else l_0_form_values), 'symptoms_other'))
    yield '"\n          placeholder="Your answer"\n          enterkeyhint="next"\n        >\n      </div>\n    </fieldset>\n  </div>\n\n  <!-- 11. Medication Change Today -->\n  <div class="card">\n    <div class="q-card-inner">\n      <label class="q-title" for="medication_change">Medication Change Today</label>\n      <input\n        type="text"\n        id="medication_change"\n        name="medication_change"\n        value="'
    yield escape(environment.getattr((undefined(name='form_values') if l_0_form_values is missing else l_0_form_values), 'medication_change'))
    yield '"\n        placeholder="Your answer"\n        enterkeyhint="next"\n      >\n    </div>\n  </div>\n\n  <!-- 12. Notes -->\n  <div class="card">\n    <div class="q-card-inner">\n      <label class="q-title" for="notes">Notes <span class="req-star" aria-hidden="true">*</span></label>\n      <span id="notes-hint" class="q-desc">At least three or four words about what happened today so you can remember the day when reviewing these entries.</span>\n      <textarea\n        id="notes"\n        name="notes"\n        rows="3"\n        placeholder="Your answer"\n        required\n        enterkeyhint="enter"\n        aria-describedby="notes-hint"\n        aria-invalid="'
    yield escape(('true' if context.call(environment.getattr((undefined(name='errors') if l_0_errors is missing else l_0_errors), 'get'), 'notes', _block_vars=_block_vars) else 'false'))
    yield '"\n        data-error="notes-error"\n      >'
    yield escape(environment.getattr((undefined(name='form_values') if l_0_form_values is missing else l_0_form_values), 'notes'))
    yield '</textarea>\n      <div id="notes-error" class="error-msg'
    if context.call(environment.getattr((undefined(name='errors') if l_0_errors is missing else l_0_errors), 'get'), 'notes', _block_vars=_block_vars):
        pass
        yield ' server-error'
    yield '">\n        <span role="img" aria-label="Error">✕</span> '
    yield escape(context.call(environment.getattr((undefined(name='errors') if l_0_errors is missing else l_0_errors), 'get'), 'notes', 'Enter reflection notes about today.', _block_vars=_block_vars))
    yield '\n      </div>\n    </div>\n  </div>\n\n  <div class="actions-row">\n    <div style="display:flex;align-items:center;gap:0.75rem;">\n      <button type="submit" id="submit-btn" class="btn btn-primary">Submit</button>\n      <span id="draft-status" class="q-desc" role="status" style="margin:0;"></span>\n    </div>\n    <button type="reset" class="btn btn-text">Clear form</button>\n  </div>\n</form>\n\n<footer class="form-footer">\n  <p>Saves to your private Google Sheet and submits to your doctor\'s form.</p>\n</footer>\n'

def block_scripts(context, missing=missing):
    resolve = context.resolve_or_missing
    undefined = environment.undefined
    concat = environment.concat
    cond_expr_undefined = Undefined
    if 0: yield None
    _block_vars = {}
    pass
    yield '\n<script>\n  (() => {\n    const form = document.getElementById(\'reflection-form\');\n    const submitBtn = document.getElementById(\'submit-btn\');\n    const draftStatus = document.getElementById(\'draft-status\');\n    if (!form) return;\n\n    const DRAFT_PREFIX = \'dr_draft_\';\n    const DRAFT_DEBOUNCE_MS = 250;\n    const dateInput = document.getElementById(\'date\');\n    const draftKey = () => `${DRAFT_PREFIX}${(dateInput && dateInput.value) || \'today\'}`;\n    const BIOMETRIC_FIELDS = [\'bedtime\', \'wake_time\', \'hours_slept\', \'hrv_ms\'];\n    const TEXT_FIELDS = [\'symptoms_other\', \'medication_change\', \'notes\'];\n    const RADIO_FIELDS = [\'anxiety\', \'sensitivity\', \'outlook\', \'mental_speed\'];\n    const editedBiometrics = new Set();\n\n    const symptomInputs = Array.from(form.querySelectorAll(\'input[name="symptoms"]\'));\n    const radioGroups = Object.fromEntries(\n      RADIO_FIELDS.map((name) => [name, Array.from(form.querySelectorAll(`input[name="${name}"]`))])\n    );\n\n    let saveTimer = null;\n    let draftDirty = false;\n    let lastSavedKey = null;\n    let lastSavedPayload = null;\n    let lastStatusMsg = draftStatus ? draftStatus.textContent : \'\';\n\n    const setDraftStatus = (msg) => {\n      if (draftStatus && lastStatusMsg !== msg) {\n        lastStatusMsg = msg;\n        draftStatus.textContent = msg;\n      }\n    };\n\n    const pruneOldDrafts = (keepKey) => {\n      try {\n        for (let i = localStorage.length - 1; i >= 0; i--) {\n          const k = localStorage.key(i);\n          if (k && k.startsWith(DRAFT_PREFIX) && k !== keepKey) {\n            localStorage.removeItem(k);\n          }\n        }\n      } catch {}\n    };\n\n    const buildDraftPayload = () => {\n      const draft = { editedBiometrics: Array.from(editedBiometrics) };\n      BIOMETRIC_FIELDS.forEach((name) => {\n        const el = form.elements.namedItem(name);\n        if (el && editedBiometrics.has(name)) draft[name] = el.value;\n      });\n      TEXT_FIELDS.forEach((name) => {\n        const el = form.elements.namedItem(name);\n        if (el) draft[name] = el.value;\n      });\n      RADIO_FIELDS.forEach((name) => {\n        const checked = radioGroups[name].find((el) => el.checked);\n        if (checked) draft[name] = checked.value;\n      });\n      const selectedSymptoms = [];\n      for (let i = 0; i < symptomInputs.length; i++) {\n        if (symptomInputs[i].checked) selectedSymptoms.push(symptomInputs[i].value);\n      }\n      draft.symptoms = selectedSymptoms;\n      return JSON.stringify(draft);\n    };\n\n    const saveDraft = () => {\n      if (saveTimer !== null) {\n        clearTimeout(saveTimer);\n        saveTimer = null;\n      }\n      draftDirty = false;\n      try {\n        const key = draftKey();\n        const payload = buildDraftPayload();\n        if (key === lastSavedKey && payload === lastSavedPayload) return;\n        localStorage.setItem(key, payload);\n        lastSavedKey = key;\n        lastSavedPayload = payload;\n        setDraftStatus(\'Draft saved\');\n      } catch {}\n    };\n\n    const scheduleDraftSave = () => {\n      draftDirty = true;\n      if (saveTimer !== null) clearTimeout(saveTimer);\n      saveTimer = setTimeout(saveDraft, DRAFT_DEBOUNCE_MS);\n    };\n\n    const flushDraft = () => {\n      if (draftDirty || saveTimer !== null) saveDraft();\n    };\n\n    const restoreDraft = () => {\n      if (form.dataset.hasServerErrors === \'1\') return;\n      try {\n        const key = draftKey();\n        pruneOldDrafts(key);\n        const raw = localStorage.getItem(key);\n        if (!raw) return;\n        const draft = JSON.parse(raw);\n        if (!draft || typeof draft !== \'object\') return;\n        let restored = false;\n        const savedEdited = new Set(Array.isArray(draft.editedBiometrics) ? draft.editedBiometrics : []);\n        BIOMETRIC_FIELDS.forEach((name) => {\n          const el = form.elements.namedItem(name);\n          if (el && draft[name] !== undefined && (savedEdited.has(name) || !el.value)) {\n            el.value = draft[name];\n            editedBiometrics.add(name);\n            restored = true;\n          }\n        });\n        TEXT_FIELDS.forEach((name) => {\n          const el = form.elements.namedItem(name);\n          if (el && typeof draft[name] === \'string\' && draft[name] !== \'\') {\n            el.value = draft[name];\n            restored = true;\n          }\n        });\n        RADIO_FIELDS.forEach((name) => {\n          if (draft[name] !== undefined && draft[name] !== \'\') {\n            const targetValue = String(draft[name]);\n            const target = radioGroups[name].find((el) => el.value === targetValue);\n            if (target) {\n              target.checked = true;\n              restored = true;\n            }\n          }\n        });\n        if (Array.isArray(draft.symptoms) && draft.symptoms.length > 0) {\n          const wanted = new Set(draft.symptoms);\n          symptomInputs.forEach((el) => {\n            if (wanted.has(el.value)) {\n              el.checked = true;\n              restored = true;\n            }\n          });\n        }\n        if (restored) {\n          lastSavedKey = key;\n          lastSavedPayload = buildDraftPayload();\n          setDraftStatus(\'Restored unsaved draft\');\n        }\n      } catch {}\n    };\n\n    restoreDraft();\n\n    const linkError = (el, shown) => {\n      const errorId = el.dataset.error;\n      if (!errorId) return;\n      const ids = (el.getAttribute(\'aria-describedby\') || \'\')\n        .split(/\\s+/)\n        .filter((id) => id && id !== errorId);\n      if (shown) ids.push(errorId);\n      if (ids.length) el.setAttribute(\'aria-describedby\', ids.join(\' \'));\n      else el.removeAttribute(\'aria-describedby\');\n    };\n\n    const announcer = document.createElement(\'div\');\n    announcer.setAttribute(\'aria-live\', \'polite\');\n    announcer.classList.add(\'visually-hidden\');\n    document.body.append(announcer);\n    let announceTimer;\n    let announcedField;\n\n    const spokenText = (node) => {\n      const copy = node.cloneNode(true);\n      copy.querySelectorAll(\'[aria-hidden="true"]\').forEach((n) => n.remove());\n      copy.querySelectorAll(\'[role="img"][aria-label]\').forEach((n) =>\n        n.replaceWith(`${n.getAttribute(\'aria-label\')}: `)\n      );\n      return copy.textContent.replace(/\\s+/g, \' \').trim();\n    };\n\n    const announceError = (el) => {\n      const error = document.getElementById(el.dataset.error);\n      if (!error) return;\n      const label = el.labels?.[0] ? `${spokenText(el.labels[0])}: ` : \'\';\n      clearTimeout(announceTimer);\n      announcer.textContent = \'\';\n      announcedField = el;\n      announceTimer = setTimeout(() => {\n        announcer.textContent = label + spokenText(error);\n      }, 500);\n    };\n\n    const supportsUserInvalid = typeof CSS !== \'undefined\' && CSS.supports(\'selector(:user-invalid)\');\n    const dirtyState = new WeakMap();\n    const flagged = new WeakSet();\n    const announced = new WeakSet();\n\n    const syncAria = (el, announce = false) => {\n      if (!el.matches?.(\'input, textarea\')) return;\n      if (el.type === \'radio\' || el.type === \'checkbox\') return;\n      const invalid = supportsUserInvalid\n        ? el.matches(\':user-invalid\')\n        : el.classList.contains(\'user-invalid-fallback\');\n      if (invalid) {\n        if (announce && !announced.has(el)) {\n          announceError(el);\n          announced.add(el);\n        }\n        el.setAttribute(\'aria-invalid\', \'true\');\n        linkError(el, true);\n        flagged.add(el);\n      } else if (flagged.has(el) || el.getAttribute(\'aria-invalid\') !== \'true\') {\n        el.setAttribute(\'aria-invalid\', \'false\');\n        linkError(el, false);\n        flagged.delete(el);\n        announced.delete(el);\n        if (announcedField === el) {\n          clearTimeout(announceTimer);\n          announcer.textContent = \'\';\n        }\n      }\n    };\n\n    const updateFallback = (input, announce = false) => {\n      if (supportsUserInvalid || !input.checkValidity) return;\n      const isValid = input.validity.valid;\n      input.classList.toggle(\'user-invalid-fallback\', !isValid);\n      input.classList.toggle(\'user-valid-fallback\', isValid);\n      syncAria(input, announce);\n    };\n\n    form.querySelectorAll(\'input, textarea\').forEach((el) => {\n      if (el.getAttribute(\'aria-invalid\') === \'true\') {\n        linkError(el, true);\n      } else {\n        syncAria(el);\n      }\n    });\n\n    form.addEventListener(\'blur\', (e) => {\n      const el = e.target;\n      if (!supportsUserInvalid && el.checkValidity) {\n        const state = dirtyState.get(el) || { interacted: false, blurred: false };\n        state.blurred = true;\n        dirtyState.set(el, state);\n        if (state.interacted) updateFallback(el, true);\n        return;\n      }\n      syncAria(el, true);\n    }, true);\n\n    form.addEventListener(\'input\', (e) => {\n      const el = e.target;\n      if (el.name && BIOMETRIC_FIELDS.includes(el.name)) {\n        editedBiometrics.add(el.name);\n      }\n      scheduleDraftSave();\n      if (!supportsUserInvalid && el.checkValidity) {\n        const state = dirtyState.get(el) || { interacted: false, blurred: false };\n        state.interacted = true;\n        dirtyState.set(el, state);\n        if (state.blurred) updateFallback(el, false);\n        return;\n      }\n      if (el.hasAttribute(\'aria-invalid\')) syncAria(el, false);\n    });\n\n    form.addEventListener(\'change\', (e) => {\n      const el = e.target;\n      if (el.name && BIOMETRIC_FIELDS.includes(el.name)) {\n        editedBiometrics.add(el.name);\n      }\n      saveDraft();\n    });\n\n    document.addEventListener(\'visibilitychange\', () => {\n      if (document.visibilityState === \'hidden\') flushDraft();\n    });\n    window.addEventListener(\'pagehide\', flushDraft);\n\n    form.addEventListener(\'invalid\', (e) => {\n      const el = e.target;\n      announced.add(el);\n      if (!supportsUserInvalid && el.checkValidity) {\n        dirtyState.set(el, { interacted: true, blurred: true });\n        updateFallback(el, false);\n      } else {\n        syncAria(el, false);\n      }\n    }, true);\n\n    form.addEventListener(\'reset\', () => {\n      if (saveTimer !== null) {\n        clearTimeout(saveTimer);\n        saveTimer = null;\n      }\n      draftDirty = false;\n      lastSavedKey = null;\n      lastSavedPayload = null;\n      try { localStorage.removeItem(draftKey()); } catch {}\n      editedBiometrics.clear();\n      setDraftStatus(\'\');\n      setTimeout(() => {\n        form.querySelectorAll(\'input, textarea\').forEach((el) => {\n          dirtyState.delete(el);\n          el.classList.remove(\'user-invalid-fallback\', \'user-valid-fallback\');\n          syncAria(el, false);\n        });\n        form.querySelectorAll(\'.error-msg.server-error\').forEach((el) => {\n          el.classList.remove(\'server-error\');\n        });\n      }, 0);\n    });\n\n    form.addEventListener(\'submit\', () => {\n      flushDraft();\n      if (form.checkValidity() && submitBtn) {\n        submitBtn.disabled = true;\n        submitBtn.textContent = \'Submitting...\';\n      }\n    });\n\n    const summary = document.getElementById(\'error-summary\');\n    if (summary) summary.focus();\n  })();\n</script>\n'

blocks = {'title': block_title, 'content': block_content, 'scripts': block_scripts}
debug_info = '1=12&2=17&4=29&11=57&15=61&24=63&26=66&30=69&33=72&34=76&40=81&44=84&45=88&54=93&60=100&68=107&70=110&72=112&73=117&75=120&76=122&85=128&86=130&87=132&88=136&99=142&101=144&104=146&105=150&119=152&122=154&125=156&126=160&140=162&143=164&146=166&147=170&161=172&170=174&173=176&174=180&187=182&194=184&197=186&198=190&229=192&231=196&232=198&235=200&237=202&238=204&239=208&245=214&246=218&277=220&279=224&280=226&283=228&285=230&286=232&287=236&293=242&294=246&330=248&332=252&333=254&336=256&338=258&339=260&340=264&346=270&347=274&383=276&385=280&386=282&389=284&391=286&392=288&393=292&399=298&400=302&410=305&414=309&416=311&417=313&419=317&429=323&445=325&465=327&467=329&468=331&469=335&488=338'