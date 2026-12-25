from jinja2.runtime import LoopContext, Macro, Markup, Namespace, TemplateNotFound, TemplateReference, TemplateRuntimeError, Undefined, escape, identity, internalcode, markup_join, missing, str_join
name = 'success.html'

def root(context, missing=missing):
    resolve = context.resolve_or_missing
    undefined = environment.undefined
    concat = environment.concat
    cond_expr_undefined = Undefined
    if 0: yield None
    parent_template = None
    pass
    parent_template = environment.get_template('base.html', 'success.html')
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
    l_0_submission = resolve('submission')
    pass
    yield 'Reflection Submitted — '
    yield escape(environment.getattr((undefined(name='submission') if l_0_submission is missing else l_0_submission), 'date'))

def block_content(context, missing=missing):
    resolve = context.resolve_or_missing
    undefined = environment.undefined
    concat = environment.concat
    cond_expr_undefined = Undefined
    if 0: yield None
    _block_vars = {}
    l_0_submission = resolve('submission')
    l_0_sheets_saved = resolve('sheets_saved')
    l_0_sheets_error = resolve('sheets_error')
    l_0_doctor_result = resolve('doctor_result')
    l_0_symptoms_display = resolve('symptoms_display')
    l_0_extra_metrics_count = resolve('extra_metrics_count')
    l_0_extra_metrics = resolve('extra_metrics')
    pass
    yield '\n<header class="card title-card">\n  <div class="title-card-header">\n    <h1>Daily Reflection</h1>\n    <p class="subtitle">Your response has been recorded for '
    yield escape(environment.getattr((undefined(name='submission') if l_0_submission is missing else l_0_submission), 'date'))
    yield '.</p>\n  </div>\n</header>\n\n'
    if (undefined(name='sheets_saved') if l_0_sheets_saved is missing else l_0_sheets_saved):
        pass
        yield '\n<div class="banner banner-success" role="status">\n  <p><span aria-hidden="true">✓</span> <strong>Saved to Google Sheets:</strong> Yes</p>\n</div>\n'
    else:
        pass
        yield '\n<div class="banner banner-error" role="alert">\n  <p><span aria-hidden="true">✕</span> <strong>Saved to Google Sheets:</strong> No</p>\n  '
        if (undefined(name='sheets_error') if l_0_sheets_error is missing else l_0_sheets_error):
            pass
            yield '\n  <p>'
            yield escape((undefined(name='sheets_error') if l_0_sheets_error is missing else l_0_sheets_error))
            yield '</p>\n  '
        yield '\n</div>\n'
    yield '\n\n'
    if environment.getattr((undefined(name='doctor_result') if l_0_doctor_result is missing else l_0_doctor_result), 'submitted'):
        pass
        yield '\n<div class="banner banner-success" role="status">\n  <p><span aria-hidden="true">✓</span> <strong>Submitted to Doctor\'s Form:</strong> Yes</p>\n</div>\n'
    else:
        pass
        yield '\n<div class="banner banner-warn" role="status">\n  '
        if (environment.getattr((undefined(name='doctor_result') if l_0_doctor_result is missing else l_0_doctor_result), 'mode') == 'prefill_link'):
            pass
            yield '\n  <p><span aria-hidden="true">↗</span> <strong>Submitted to Doctor\'s Form:</strong> Ready to open (pre-fill link mode)</p>\n  '
        else:
            pass
            yield '\n  <p><span aria-hidden="true">⚠</span> <strong>Submitted to Doctor\'s Form:</strong> No</p>\n  '
            if environment.getattr((undefined(name='doctor_result') if l_0_doctor_result is missing else l_0_doctor_result), 'error'):
                pass
                yield '\n  <p>'
                yield escape(environment.getattr((undefined(name='doctor_result') if l_0_doctor_result is missing else l_0_doctor_result), 'error'))
                yield '</p>\n  '
            yield '\n  '
        yield '\n\n  '
        if environment.getattr((undefined(name='doctor_result') if l_0_doctor_result is missing else l_0_doctor_result), 'prefill_url'):
            pass
            yield '\n  <p style="margin-block-start: 0.75rem;">\n    <a\n      href="'
            yield escape(environment.getattr((undefined(name='doctor_result') if l_0_doctor_result is missing else l_0_doctor_result), 'prefill_url'))
            yield '"\n      target="_blank"\n      rel="noopener noreferrer"\n      class="btn btn-primary"\n    >Open Pre-filled Doctor Form</a>\n  </p>\n  '
        yield '\n</div>\n'
    yield '\n\n<section class="card" aria-label="Submitted values">\n  <dl class="summary-list">\n    <dt>Date</dt>\n    <dd>'
    yield escape(environment.getattr((undefined(name='submission') if l_0_submission is missing else l_0_submission), 'date'))
    yield '</dd>\n\n    <dt>To Bed</dt>\n    <dd>'
    yield escape(environment.getattr((undefined(name='submission') if l_0_submission is missing else l_0_submission), 'bedtime'))
    yield '</dd>\n\n    <dt>Out of Bed</dt>\n    <dd>'
    yield escape(environment.getattr((undefined(name='submission') if l_0_submission is missing else l_0_submission), 'wake_time'))
    yield '</dd>\n\n    <dt>Sleep Hrs</dt>\n    <dd>'
    yield escape(environment.getattr((undefined(name='submission') if l_0_submission is missing else l_0_submission), 'hours_slept'))
    yield '</dd>\n\n    <dt>HRV</dt>\n    <dd>'
    yield escape((environment.getattr((undefined(name='submission') if l_0_submission is missing else l_0_submission), 'hrv_ms') if environment.getattr((undefined(name='submission') if l_0_submission is missing else l_0_submission), 'hrv_ms') else '—'))
    yield '</dd>\n\n    <dt>Anxiety</dt>\n    <dd>'
    yield escape(environment.getattr((undefined(name='submission') if l_0_submission is missing else l_0_submission), 'anxiety'))
    yield ' / 5</dd>\n\n    <dt>Sensitivity</dt>\n    <dd>'
    yield escape(environment.getattr((undefined(name='submission') if l_0_submission is missing else l_0_submission), 'sensitivity'))
    yield ' / 5</dd>\n\n    <dt>Outlook</dt>\n    <dd>'
    yield escape(environment.getattr((undefined(name='submission') if l_0_submission is missing else l_0_submission), 'outlook'))
    yield ' / 10</dd>\n\n    <dt>Mental Speed</dt>\n    <dd>'
    yield escape(environment.getattr((undefined(name='submission') if l_0_submission is missing else l_0_submission), 'mental_speed'))
    yield ' / 10</dd>\n\n    <dt>Symptoms</dt>\n    <dd>'
    yield escape(((undefined(name='symptoms_display') if l_0_symptoms_display is missing else l_0_symptoms_display) if (undefined(name='symptoms_display') if l_0_symptoms_display is missing else l_0_symptoms_display) else '—'))
    yield '</dd>\n\n    <dt>Medication Change</dt>\n    <dd>'
    yield escape((environment.getattr((undefined(name='submission') if l_0_submission is missing else l_0_submission), 'medication_change') if environment.getattr((undefined(name='submission') if l_0_submission is missing else l_0_submission), 'medication_change') else '—'))
    yield '</dd>\n\n    <dt>Notes</dt>\n    <dd>'
    yield escape((environment.getattr((undefined(name='submission') if l_0_submission is missing else l_0_submission), 'notes') if environment.getattr((undefined(name='submission') if l_0_submission is missing else l_0_submission), 'notes') else '—'))
    yield '</dd>\n  </dl>\n</section>\n\n'
    if (undefined(name='extra_metrics_count') if l_0_extra_metrics_count is missing else l_0_extra_metrics_count):
        pass
        yield '\n<section class="card" aria-label="Additional metrics archived to Google Sheets">\n  <p class="q-title" style="margin-block-end: 0.5rem;">Also archived to Google Sheets</p>\n  <dl class="extra-metrics-grid">\n    '
        for (l_1_key, l_1_val) in context.call(environment.getattr((undefined(name='extra_metrics') if l_0_extra_metrics is missing else l_0_extra_metrics), 'items'), _block_vars=_block_vars):
            l_1_extra_metric_labels = resolve('extra_metric_labels')
            _loop_vars = {}
            pass
            yield '\n    '
            if l_1_val:
                pass
                yield '\n    <div>\n      <dt>'
                yield escape(environment.getitem((undefined(name='extra_metric_labels') if l_1_extra_metric_labels is missing else l_1_extra_metric_labels), l_1_key))
                yield '</dt>\n      <dd>'
                yield escape(l_1_val)
                yield '</dd>\n    </div>\n    '
            yield '\n    '
        l_1_key = l_1_val = l_1_extra_metric_labels = missing
        yield '\n  </dl>\n</section>\n'
    yield '\n\n<div class="actions-row">\n  <a href="/" class="btn btn-text">Submit another response</a>\n  <a href="/insights" class="btn btn-secondary">View Insights</a>\n</div>\n'

def block_scripts(context, missing=missing):
    resolve = context.resolve_or_missing
    undefined = environment.undefined
    concat = environment.concat
    cond_expr_undefined = Undefined
    if 0: yield None
    _block_vars = {}
    l_0_submission = resolve('submission')
    try:
        t_1 = environment.filters['tojson']
    except KeyError:
        @internalcode
        def t_1(*unused):
            raise TemplateRuntimeError("No filter named 'tojson' found.")
    pass
    yield "\n<script>\n  try { localStorage.removeItem('dr_draft_' + "
    yield escape(t_1(context.eval_ctx, environment.getattr((undefined(name='submission') if l_0_submission is missing else l_0_submission), 'date')))
    yield '); } catch {}\n</script>\n'

blocks = {'title': block_title, 'content': block_content, 'scripts': block_scripts}
debug_info = '1=12&2=17&4=29&8=45&12=47&19=53&20=56&25=60&31=66&35=72&36=75&40=79&43=82&56=86&59=88&62=90&65=92&68=94&71=96&74=98&77=100&80=102&83=104&86=106&89=108&93=110&97=113&98=118&100=121&101=123&115=130&117=146'