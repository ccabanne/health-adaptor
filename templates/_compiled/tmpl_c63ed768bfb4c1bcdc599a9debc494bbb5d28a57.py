from jinja2.runtime import LoopContext, Macro, Markup, Namespace, TemplateNotFound, TemplateReference, TemplateRuntimeError, Undefined, escape, identity, internalcode, markup_join, missing, str_join
name = 'insights.html'

def root(context, missing=missing):
    resolve = context.resolve_or_missing
    undefined = environment.undefined
    concat = environment.concat
    cond_expr_undefined = Undefined
    if 0: yield None
    parent_template = None
    pass
    parent_template = environment.get_template('base.html', 'insights.html')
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
    l_0_stats = resolve('stats')
    pass
    yield 'Trend Insights — '
    yield escape(environment.getattr((undefined(name='stats') if l_0_stats is missing else l_0_stats), 'as_of_date'))

def block_head(context, missing=missing):
    resolve = context.resolve_or_missing
    undefined = environment.undefined
    concat = environment.concat
    cond_expr_undefined = Undefined
    if 0: yield None
    _block_vars = {}
    pass
    yield '\n<style>\n  .stats-table {\n    width: 100%;\n    border-collapse: collapse;\n    font-size: 0.875rem;\n  }\n  .stats-table th,\n  .stats-table td {\n    text-align: left;\n    padding: 0.5rem 0.5rem;\n    border-bottom: 1px solid var(--border-subtle);\n    white-space: nowrap;\n  }\n  .stats-table th {\n    color: var(--muted);\n    font-weight: 500;\n    font-size: 0.8rem;\n  }\n  .sparkline-cell {\n    line-height: 0;\n  }\n  .sparkline {\n    display: block;\n    overflow: visible;\n  }\n  .insight-body h3 {\n    font-size: 1.05rem;\n    color: var(--primary);\n    margin: 1rem 0 0.375rem;\n  }\n  .insight-body h3:first-child {\n    margin-top: 0;\n  }\n  .insight-body h4 {\n    font-size: 0.95rem;\n    margin: 0.75rem 0 0.25rem;\n  }\n  .insight-body p,\n  .insight-body ul {\n    margin: 0 0 0.625rem;\n    font-size: 0.95rem;\n  }\n  .insight-body ul {\n    padding-inline-start: 1.25rem;\n  }\n</style>\n'

def block_content(context, missing=missing):
    resolve = context.resolve_or_missing
    undefined = environment.undefined
    concat = environment.concat
    cond_expr_undefined = Undefined
    if 0: yield None
    _block_vars = {}
    l_0_stats = resolve('stats')
    l_0_email = resolve('email')
    l_0_load_error = resolve('load_error')
    l_0_llm_error = resolve('llm_error')
    l_0_digest_saved = resolve('digest_saved')
    l_0_digest_save_error = resolve('digest_save_error')
    l_0_csrf_token = resolve('csrf_token')
    l_0_llm_provider = resolve('llm_provider')
    l_0_llm_model = resolve('llm_model')
    l_0_summary_html = resolve('summary_html')
    l_0_model_label = resolve('model_label')
    l_0_summary_md = resolve('summary_md')
    l_0_dict = resolve('dict')
    l_0_s7 = resolve('s7')
    try:
        t_1 = environment.filters['safe']
    except KeyError:
        @internalcode
        def t_1(*unused):
            raise TemplateRuntimeError("No filter named 'safe' found.")
    try:
        t_2 = environment.tests['none']
    except KeyError:
        @internalcode
        def t_2(*unused):
            raise TemplateRuntimeError("No test named 'none' found.")
    try:
        t_3 = environment.tests['sameas']
    except KeyError:
        @internalcode
        def t_3(*unused):
            raise TemplateRuntimeError("No test named 'sameas' found.")
    pass
    yield '\n<header class="card title-card">\n  <div class="title-card-header">\n    <h1>Trend Insights</h1>\n    <p class="subtitle">7-day vs. 30-day rolling summary &middot; '
    yield escape(environment.getattr((undefined(name='stats') if l_0_stats is missing else l_0_stats), 'as_of_date'))
    yield '</p>\n  </div>\n  <hr class="title-divider">\n  <div class="account-row">\n    <span class="account-meta">'
    yield escape((undefined(name='email') if l_0_email is missing else l_0_email))
    yield ' &middot; '
    yield escape(environment.getattr((undefined(name='stats') if l_0_stats is missing else l_0_stats), 'entries_7d'))
    yield 'd (7d) / '
    yield escape(environment.getattr((undefined(name='stats') if l_0_stats is missing else l_0_stats), 'entries_30d'))
    yield 'd (30d)</span>\n    <a href="/" class="btn btn-text">Back to form</a>\n  </div>\n</header>\n\n'
    if (undefined(name='load_error') if l_0_load_error is missing else l_0_load_error):
        pass
        yield '\n<div class="banner banner-error" role="alert">\n  <p><strong>Could not load spreadsheet data:</strong> '
        yield escape((undefined(name='load_error') if l_0_load_error is missing else l_0_load_error))
        yield '</p>\n</div>\n'
    yield '\n\n'
    if (undefined(name='llm_error') if l_0_llm_error is missing else l_0_llm_error):
        pass
        yield '\n<div class="banner banner-error" role="alert">\n  <p><strong>AI summary failed:</strong> '
        yield escape((undefined(name='llm_error') if l_0_llm_error is missing else l_0_llm_error))
        yield '</p>\n</div>\n'
    yield '\n\n'
    if t_3((undefined(name='digest_saved') if l_0_digest_saved is missing else l_0_digest_saved), True):
        pass
        yield '\n<div class="banner banner-success" role="status">\n  <p><span aria-hidden="true">✓</span> Saved a copy to the <strong>Digests</strong> tab in Google Sheets.</p>\n</div>\n'
    elif t_3((undefined(name='digest_saved') if l_0_digest_saved is missing else l_0_digest_saved), False):
        pass
        yield '\n<div class="banner banner-warn" role="status">\n  <p><strong>Could not save to Digests tab:</strong> '
        yield escape((undefined(name='digest_save_error') if l_0_digest_save_error is missing else l_0_digest_save_error))
        yield '</p>\n</div>\n'
    yield '\n\n<section class="card" aria-label="Generate AI trend summary">\n  <form method="POST" action="/insights/generate" id="insights-form">\n    <input type="hidden" name="csrf_token" value="'
    yield escape((undefined(name='csrf_token') if l_0_csrf_token is missing else l_0_csrf_token))
    yield '">\n    <p class="q-title">AI Trend Analysis</p>\n    <p class="q-desc" style="margin-block-end: 0.75rem;">\n      Uses <strong>'
    yield escape((undefined(name='llm_provider') if l_0_llm_provider is missing else l_0_llm_provider))
    yield ' / '
    yield escape((undefined(name='llm_model') if l_0_llm_model is missing else l_0_llm_model))
    yield '</strong> to synthesize your pre-computed stats, symptoms, medication changes, and notes.\n    </p>\n    <div class="checkbox-item" style="margin-block-end: 0.875rem;">\n      <input type="checkbox" id="save_to_sheet" name="save_to_sheet" value="1">\n      <label for="save_to_sheet">Also save this summary to the <strong>Digests</strong> tab</label>\n    </div>\n    <button type="submit" id="generate-btn" class="btn btn-primary" '
    if (undefined(name='load_error') if l_0_load_error is missing else l_0_load_error):
        pass
        yield 'disabled'
    yield '>\n      Generate AI Trend Summary\n    </button>\n  </form>\n</section>\n\n'
    if (undefined(name='summary_html') if l_0_summary_html is missing else l_0_summary_html):
        pass
        yield '\n<section class="card" aria-label="AI trend summary">\n  <div style="display:flex;align-items:center;justify-content:space-between;gap:0.75rem;margin-block-end:0.75rem;">\n    <div>\n      <p class="q-title" style="margin:0;">Summary</p>\n      <span class="q-desc" style="margin:0;">Generated by '
        yield escape((undefined(name='model_label') if l_0_model_label is missing else l_0_model_label))
        yield '</span>\n    </div>\n    <button type="button" id="copy-btn" class="btn btn-secondary">Copy summary</button>\n  </div>\n  <div class="insight-body">'
        yield escape(t_1((undefined(name='summary_html') if l_0_summary_html is missing else l_0_summary_html)))
        yield '</div>\n  <textarea id="raw-summary" class="visually-hidden" aria-hidden="true">'
        yield escape((undefined(name='summary_md') if l_0_summary_md is missing else l_0_summary_md))
        yield '</textarea>\n</section>\n'
    yield '\n\n<section class="card" aria-label="7-day vs 30-day metrics">\n  <p class="q-title" style="margin-block-end: 0.5rem;">7-Day vs. 30-Day Averages</p>\n  <p class="q-desc" style="margin-block-end: 0.75rem;">\n    Bedtime: 7d <strong>'
    yield escape((environment.getattr((undefined(name='stats') if l_0_stats is missing else l_0_stats), 'avg_bedtime_7d') or '—'))
    yield '</strong> / 30d <strong>'
    yield escape((environment.getattr((undefined(name='stats') if l_0_stats is missing else l_0_stats), 'avg_bedtime_30d') or '—'))
    yield '</strong>\n    &middot;\n    Wake: 7d <strong>'
    yield escape((environment.getattr((undefined(name='stats') if l_0_stats is missing else l_0_stats), 'avg_wake_7d') or '—'))
    yield '</strong> / 30d <strong>'
    yield escape((environment.getattr((undefined(name='stats') if l_0_stats is missing else l_0_stats), 'avg_wake_30d') or '—'))
    yield '</strong>\n  </p>\n\n  '
    if environment.getattr((undefined(name='stats') if l_0_stats is missing else l_0_stats), 'metrics'):
        pass
        yield '\n  '
        if environment.getattr((undefined(name='stats') if l_0_stats is missing else l_0_stats), 'med_changes'):
            pass
            yield '\n  <p class="q-desc" style="margin-block-end: 0.5rem;">\n    <span style="color:#b36b00;font-weight:700;">┄┄</span> Medication change date\n  </p>\n  '
        yield '\n  <div style="overflow-x:auto;">\n    <table class="stats-table">\n      <thead>\n        <tr>\n          <th scope="col">Metric</th>\n          <th scope="col">30d Trend</th>\n          <th scope="col">7d Avg</th>\n          <th scope="col">30d Avg</th>\n          <th scope="col">Delta</th>\n          <th scope="col">30d Range</th>\n        </tr>\n      </thead>\n      <tbody>\n        '
        for l_1_m in environment.getattr((undefined(name='stats') if l_0_stats is missing else l_0_stats), 'metrics'):
            _loop_vars = {}
            pass
            yield '\n        <tr>\n          <td>'
            yield escape(environment.getattr(l_1_m, 'label'))
            yield '</td>\n          <td class="sparkline-cell">'
            yield escape(t_1(environment.getattr(l_1_m, 'sparkline_svg')))
            yield '</td>\n          <td>'
            if (not t_2(environment.getattr(l_1_m, 'avg_7d'))):
                pass
                yield escape(environment.getattr(l_1_m, 'avg_7d'))
                if environment.getattr(l_1_m, 'unit'):
                    pass
                    yield ' '
                    yield escape(environment.getattr(l_1_m, 'unit'))
            else:
                pass
                yield '—'
            yield '</td>\n          <td>'
            if (not t_2(environment.getattr(l_1_m, 'avg_30d'))):
                pass
                yield escape(environment.getattr(l_1_m, 'avg_30d'))
                if environment.getattr(l_1_m, 'unit'):
                    pass
                    yield ' '
                    yield escape(environment.getattr(l_1_m, 'unit'))
            else:
                pass
                yield '—'
            yield '</td>\n          <td>\n            '
            if (not t_2(environment.getattr(l_1_m, 'delta'))):
                pass
                yield '\n              '
                if (environment.getattr(l_1_m, 'delta') > 0):
                    pass
                    yield '+'
                yield escape(environment.getattr(l_1_m, 'delta'))
                yield '\n            '
            else:
                pass
                yield '—'
            yield '\n          </td>\n          <td>'
            if ((not t_2(environment.getattr(l_1_m, 'min_30d'))) and (not t_2(environment.getattr(l_1_m, 'max_30d')))):
                pass
                yield escape(environment.getattr(l_1_m, 'min_30d'))
                yield '–'
                yield escape(environment.getattr(l_1_m, 'max_30d'))
            else:
                pass
                yield '—'
            yield '</td>\n        </tr>\n        '
        l_1_m = missing
        yield '\n      </tbody>\n    </table>\n  </div>\n  '
    else:
        pass
        yield '\n  <p class="q-desc" style="margin:0;">No logged rows found in the past 30 days yet.</p>\n  '
    yield '\n</section>\n\n'
    if ((environment.getattr((undefined(name='stats') if l_0_stats is missing else l_0_stats), 'symptoms_30d') or environment.getattr((undefined(name='stats') if l_0_stats is missing else l_0_stats), 'med_changes')) or environment.getattr((undefined(name='stats') if l_0_stats is missing else l_0_stats), 'exercises_30d')):
        pass
        yield '\n<section class="card" aria-label="Symptoms, medication changes, and workouts">\n  '
        if environment.getattr((undefined(name='stats') if l_0_stats is missing else l_0_stats), 'symptoms_30d'):
            pass
            yield '\n  <p class="q-title" style="margin-block-end: 0.375rem;">Symptoms (7d / 30d)</p>\n  <ul style="margin:0 0 1rem;padding-inline-start:1.25rem;font-size:0.925rem;">\n    '
            l_0_s7 = context.call((undefined(name='dict') if l_0_dict is missing else l_0_dict), environment.getattr((undefined(name='stats') if l_0_stats is missing else l_0_stats), 'symptoms_7d'), _block_vars=_block_vars)
            _block_vars['s7'] = l_0_s7
            yield '\n    '
            for (l_1_name, l_1_cnt30) in environment.getattr((undefined(name='stats') if l_0_stats is missing else l_0_stats), 'symptoms_30d'):
                _loop_vars = {}
                pass
                yield '\n    <li>'
                yield escape(l_1_name)
                yield ': <strong>'
                yield escape(context.call(environment.getattr((undefined(name='s7') if l_0_s7 is missing else l_0_s7), 'get'), l_1_name, 0, _loop_vars=_loop_vars))
                yield '</strong> in 7d / <strong>'
                yield escape(l_1_cnt30)
                yield '</strong> in 30d</li>\n    '
            l_1_name = l_1_cnt30 = missing
            yield '\n  </ul>\n  '
        yield '\n\n  '
        if environment.getattr((undefined(name='stats') if l_0_stats is missing else l_0_stats), 'med_changes'):
            pass
            yield '\n  <p class="q-title" style="margin-block-end: 0.375rem;">Medication Changes (30d)</p>\n  <ul style="margin:0'
            if environment.getattr((undefined(name='stats') if l_0_stats is missing else l_0_stats), 'exercises_30d'):
                pass
                yield ' 0 1rem'
            yield ';padding-inline-start:1.25rem;font-size:0.925rem;">\n    '
            for l_1_mc in environment.getattr((undefined(name='stats') if l_0_stats is missing else l_0_stats), 'med_changes'):
                _loop_vars = {}
                pass
                yield '\n    <li><strong>'
                yield escape(environment.getattr(l_1_mc, 'date'))
                yield ':</strong> '
                yield escape(environment.getattr(l_1_mc, 'change'))
                yield '</li>\n    '
            l_1_mc = missing
            yield '\n  </ul>\n  '
        yield '\n\n  '
        if environment.getattr((undefined(name='stats') if l_0_stats is missing else l_0_stats), 'exercises_30d'):
            pass
            yield '\n  <p class="q-title" style="margin-block-end: 0.375rem;">Workouts (30d)</p>\n  <ul style="margin:0;padding-inline-start:1.25rem;font-size:0.925rem;">\n    '
            for l_1_ex in environment.getattr((undefined(name='stats') if l_0_stats is missing else l_0_stats), 'exercises_30d'):
                _loop_vars = {}
                pass
                yield '\n    <li><strong>'
                yield escape(environment.getattr(l_1_ex, 'date'))
                yield ':</strong> '
                yield escape(environment.getattr(l_1_ex, 'exercises'))
                yield '</li>\n    '
            l_1_ex = missing
            yield '\n  </ul>\n  '
        yield '\n</section>\n'
    yield '\n'

def block_scripts(context, missing=missing):
    resolve = context.resolve_or_missing
    undefined = environment.undefined
    concat = environment.concat
    cond_expr_undefined = Undefined
    if 0: yield None
    _block_vars = {}
    pass
    yield "\n<script>\n  (() => {\n    const form = document.getElementById('insights-form');\n    const btn = document.getElementById('generate-btn');\n    if (form && btn) {\n      form.addEventListener('submit', () => {\n        btn.disabled = true;\n        btn.textContent = 'Analyzing...';\n      });\n    }\n    const copyBtn = document.getElementById('copy-btn');\n    const raw = document.getElementById('raw-summary');\n    if (copyBtn && raw) {\n      copyBtn.addEventListener('click', async () => {\n        try {\n          await navigator.clipboard.writeText(raw.value);\n          copyBtn.textContent = 'Copied!';\n          setTimeout(() => { copyBtn.textContent = 'Copy summary'; }, 2000);\n        } catch {\n          copyBtn.textContent = 'Copy failed';\n        }\n      });\n    }\n  })();\n</script>\n"

blocks = {'title': block_title, 'head': block_head, 'content': block_content, 'scripts': block_scripts}
debug_info = '1=12&2=17&4=29&53=39&57=80&61=82&66=88&68=91&72=94&74=97&78=100&82=103&84=106&90=109&93=111&99=115&105=119&110=122&114=124&115=126&122=129&124=133&127=137&128=140&146=144&148=148&149=150&150=152&151=163&153=174&154=177&157=186&168=201&170=204&173=207&174=210&175=214&180=223&182=226&183=230&184=234&189=241&192=244&193=248&201=257'