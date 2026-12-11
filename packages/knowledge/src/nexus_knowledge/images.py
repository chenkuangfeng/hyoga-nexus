"""Static image-attribute and image-pipeline registry (WeKnora parity).

WeKnora serves two read-only registries to the knowledge-base editor: the
attributes its describe round can observe, and the pipelines that schedule the
caption / OCR work.  The editor renders its panels from these payloads, so the
data lives in one place and both the editor and any future worker integration
read the same declarations.

The declarations are copied from WeKnora ``internal/types/image_attrs.go`` and
the two pipeline files under ``internal/application/service``.  Nexus does not
run those pipelines yet; the registry exists so the editor behaves like the
reference implementation instead of silently showing an empty list.
"""
from __future__ import annotations

from typing import Any

ATTR_SCHEMA_VERSION = 'attrs/2'
ATTR_PROMPT_VERSION = 'observe/1'

IMAGE_ATTR_REGISTRY: list[dict[str, Any]] = [
    {
        'name': 'contain.text',
        'type': 'extent',
        'values': [
            {'value': 'none', 'label': 'None', 'description': 'no text at all'},
            {'value': 'sparse', 'label': 'Sparse',
             'description': 'a few words — a logo, a road sign, a single label'},
            {'value': 'block', 'label': 'Block',
             'description': 'a block of body text: screenshot, table, document page'},
        ],
        'question': 'How much body text does the image carry? Answer exactly one of: '
                    'none (no text), sparse (a few words such as a logo or a road sign), '
                    'block (a block of body text such as a screenshot, table, or document page).',
        'label': 'Text in the image',
        'description': 'How much body text the picture itself carries. '
                       'Decides whether reading its text is worth a separate OCR pass.',
        'consumers': ['ocr'],
        'inject': 'always',
    },
    {
        'name': 'contain.data_visual',
        'type': 'presence',
        'values': [
            {'value': 'true', 'label': 'Yes', 'description': 'a chart, graph or diagram with plotted values'},
            {'value': 'false', 'label': 'No', 'description': 'a photo, drawing, icon or decoration'},
        ],
        'question': 'Does the image present quantitative data as a chart, graph, diagram, or infographic '
                    '(axis labels, legends, plotted values)? Answer exactly one of: true, false.',
        'label': 'Data visual',
        'description': 'Whether the picture conveys data as a chart, graph, diagram or infographic. '
                       'Such images keep their labels on the OCR path even when the text looks sparse.',
        'consumers': ['ocr'],
        'inject': 'always',
    },
    {
        'name': 'layout.margin',
        'type': 'extent',
        'values': [
            {'value': 'none', 'label': 'None',
             'description': 'the text reaches the edges; almost no background'},
            {'value': 'small', 'label': 'Small', 'description': 'a thin band of background or whitespace'},
            {'value': 'large', 'label': 'Large',
             'description': 'plenty of non-text area: a desk, a room, a mostly empty page'},
        ],
        'question': 'How much of the frame is NOT the document itself — background, desk, or empty '
                    'space around the text? Answer exactly one of: none (text reaches the edges), '
                    'small (a thin border), large (a substantial non-text area such as a desk or '
                    'a page photographed with its surroundings).',
        'label': 'Non-text area',
        'description': 'How much background surrounds the content. Large margins mean the '
                       'page can be cropped tighter before OCR reads it.',
        'consumers': ['preprocess'],
        'internal': True,
        'inject': 'on_demand',
    },
    {
        'name': 'layout.upright',
        'type': 'presence',
        'values': [
            {'value': 'true', 'label': 'Upright', 'description': 'text reads in its normal orientation'},
            {'value': 'false', 'label': 'Rotated', 'description': 'text is turned, tilted or upside down'},
        ],
        'question': 'Is the text in the image upright — that is, in its normal reading orientation? '
                    'Text that is rotated a quarter turn, tilted by the camera, or upside down counts as false. '
                    'Answer exactly one of: true, false.',
        'label': 'Text orientation',
        'description': 'Whether the text reads the right way up. A rotated or upside-down page '
                       'is worth straightening before OCR reads it.',
        'consumers': ['preprocess'],
        'internal': True,
        'inject': 'on_demand',
    },
]

DEFAULT_IMAGE_ACTIONS: dict[str, Any] = {
    'ocr': {'on': [
        {'prop': 'contain.text', 'is': 'block'},
        {'prop': 'contain.data_visual', 'is': 'true'},
    ]},
}


def image_attr_schema() -> dict[str, Any]:
    """WeKnora ``GET /image-attrs/schema`` data object."""
    return {
        'version': ATTR_SCHEMA_VERSION,
        'prompt': ATTR_PROMPT_VERSION,
        'attributes': IMAGE_ATTR_REGISTRY,
        'default_actions': DEFAULT_IMAGE_ACTIONS,
    }


def _field(key: str, kind: str, label: str, description: str, default: Any, *,
           group: str | None = None, options: list[str] | None = None,
           decides_action: bool = False) -> dict[str, Any]:
    field: dict[str, Any] = {
        'key': key, 'type': kind, 'label': label, 'description': description,
        'default': default, 'options': options,
    }
    if group:
        field['group'] = group
    if decides_action:
        field['decides_action'] = True
    return field


_CAPTION_THINKING = _field(
    'caption.thinking_enabled', 'bool', 'Caption with thinking',
    'Let the model think before writing the caption. Rarely needed: it costs latency, and on some models long '
    'reasoning truncates the caption. Enable only when necessary.', False, group='advanced')
_OBSERVATION_THINKING = _field(
    'observation.thinking_enabled', 'bool', 'Observe and describe with thinking',
    'Let the model think before observing the attributes and describing the image. Rarely needed: it costs '
    'latency, and on some models long reasoning truncates the answer. Enable only when necessary.',
    False, group='advanced')
_OCR_THINKING = _field(
    'ocr.thinking_enabled', 'bool', 'OCR with thinking',
    'Let the model think before transcribing. Rarely needed: it costs latency, and on some models long reasoning '
    'truncates the text. Enable only when necessary.', False, group='advanced')
_PREPROCESS_MODE = _field(
    'preprocess.mode', 'enum', 'Document preprocessing',
    'Straighten and crop a photographed page before OCR reads it. Auto asks the describe round whether the page '
    'needs it; Off never does; Always does it unconditionally.', 'off',
    options=['auto', 'off', 'always'])

IMAGE_PIPELINES: list[dict[str, Any]] = [
    {
        'id': 'default',
        'name': 'Manual: pick the parsing actions',
        'description': 'The user switches the parsing actions on or off to fit the task.',
        'fields': [
            _field('caption_enabled', 'bool', 'Enable caption',
                   'Ask the model for a one-line description of every image and store it as the caption.',
                   True, decides_action=True),
            _field('ocr_enabled', 'bool', 'Enable OCR', 'Extract the text that appears in the image.',
                   True, decides_action=True),
            _CAPTION_THINKING,
            _OCR_THINKING,
            _field('note_actions', 'note', 'The two actions are independent',
                   'Switch them separately: with OCR off the image is still described, and with caption off its '
                   'text is still read. Only switching both off leaves an image untouched, which is why the panel '
                   'refuses that combination.', None, group='note'),
        ],
        'rules': [{
            'at_least_one': ['caption_enabled', 'ocr_enabled'],
            'message_key': 'imagePipeline.errors.noActionEnabled',
        }],
    },
    {
        'id': 'smartocr',
        'name': 'Observe, caption, then decide on OCR',
        'description': "Observe the image's attributes and describe it first, then decide from the attributes "
                       'whether OCR is worth a pass, saving model calls.',
        'fields': [
            _PREPROCESS_MODE,
            _field('ocr_on_unobserved', 'bool', 'OCR after an unobserved image',
                   'Still read an image whose attributes could not be observed, so a missed block of text costs '
                   'one extra call instead of being lost. Turn it off only with a model reliable enough to answer '
                   'every attribute line.', True),
            _OBSERVATION_THINKING,
            _OCR_THINKING,
            _field('note_flow', 'note', 'The observation decides',
                   'The image is described and observed first; the attributes that come back decide whether OCR '
                   'is worth a second pass at all. When they say the page needs straightening, it is straightened '
                   'and its surroundings cropped before reading — and if that step is unavailable or declines, '
                   'the original photograph is read instead, never something worse.', None, group='note'),
        ],
        'rules': [],
    },
]

_PIPELINES_BY_ID = {pipeline['id']: pipeline for pipeline in IMAGE_PIPELINES}


def image_pipelines() -> list[dict[str, Any]]:
    return IMAGE_PIPELINES


def _truthy(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().casefold() in {'1', 'true', 'yes', 'on'}
    return bool(value)


def validate_image_pipeline(pipeline_id: str | None, params: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Return every broken rule of ``pipeline_id`` as ``{message_key, field}``.

    Unknown pipelines return no violations, matching WeKnora's fallback-to-default
    resolution: a stale id must not strand a saved knowledge base.  Rule fields
    that a caller omitted read their declared defaults.
    """
    pipeline = _PIPELINES_BY_ID.get((pipeline_id or '').strip() or 'default')
    if pipeline is None:
        pipeline = _PIPELINES_BY_ID['default']
    supplied = params or {}
    defaults = {field['key']: field.get('default') for field in pipeline['fields']}
    violations: list[dict[str, Any]] = []
    for rule in pipeline.get('rules') or []:
        keys = rule.get('at_least_one') or []
        if not keys or not rule.get('message_key'):
            continue
        if any(_truthy(supplied.get(key, defaults.get(key))) for key in keys):
            continue
        violations.append({'message_key': rule['message_key'], 'field': rule.get('field') or keys[0]})
    return violations


# ---------------------------------------------------------------------------
# Gallery contract
#
# The image gallery is rendered from a self-describing contract, not from
# hardcoded client rules.  Two attribute sources contribute definitions:
#
# - ``builtin``: fields every asset already carries (caption, OCR text,
#   timestamps, enabled flag).  Their values come from the asset row rather
#   than from the observed attribute map.
# - ``system``: the attributes the observe-and-describe pipeline can produce
#   (``IMAGE_ATTR_REGISTRY``).  They default to filterable because the values
#   are small ordered sets; internal attributes steer preprocessing and are
#   deliberately kept out of the filter panel.
#
# Configuration tiers may toggle whole sources or override per-attribute
# usage.  Nexus currently reads the user tier from ``users.preferences.gallery``
# (the same storage WeKnora uses); the system and KB tiers are accepted by the
# merge function so both can be wired without changing the contract shape.
# ---------------------------------------------------------------------------

GALLERY_MODE_ALL = 'all'
GALLERY_MODE_CUSTOM = 'custom'
GALLERY_STATUS_ON = 'on'
GALLERY_STATUS_OFF = 'off'
GALLERY_MAX_ATTRIBUTES = 200

GALLERY_BUILTIN_ATTRIBUTES: list[dict[str, Any]] = [
    {
        'name': 'caption',
        'type': 'text',
        'label': 'Caption',
        'description': 'The model-generated description of the image.',
        'usage': {'in_filter': False, 'in_searchfield': True, 'in_sortfield': True},
    },
    {
        'name': 'ocr_text',
        'type': 'text',
        'label': 'OCR text',
        'description': 'Text extracted from the image by OCR.',
        'usage': {'in_filter': False, 'in_searchfield': True, 'in_sortfield': False},
    },
    {
        'name': 'created_at',
        'type': 'date',
        'label': 'Created at',
        'usage': {'in_filter': False, 'in_searchfield': False, 'in_sortfield': True},
    },
    {
        'name': 'updated_at',
        'type': 'date',
        'label': 'Updated at',
        'usage': {'in_filter': False, 'in_searchfield': False, 'in_sortfield': True},
    },
    {
        'name': 'is_enabled',
        'type': 'presence',
        'label': 'Enabled',
        'values': [
            {'value': 'true', 'label': 'Enabled'},
            {'value': 'false', 'label': 'Disabled'},
        ],
        'usage': {'in_filter': True, 'in_searchfield': False, 'in_sortfield': False},
    },
]


def _system_gallery_attributes() -> list[dict[str, Any]]:
    attrs: list[dict[str, Any]] = []
    for spec in IMAGE_ATTR_REGISTRY:
        attrs.append({
            'name': spec['name'],
            'type': spec['type'],
            'values': [dict(value) for value in spec.get('values') or []],
            'label': spec.get('label') or spec['name'],
            'description': spec.get('description') or '',
            # Extent / presence observations are filter material by default;
            # internal attributes describe the pipeline's input, not the
            # library, so they stay out of the filter UI.
            'usage': {'in_filter': not bool(spec.get('internal')),
                      'in_searchfield': False, 'in_sortfield': False},
        })
    return attrs


def gallery_attr_id(source: str, name: str) -> str:
    """Namespaced id the gallery uses on the wire (``system:contain.text``)."""
    return f'{source}:{name}'


def split_gallery_attr_id(value: str) -> tuple[str, str] | None:
    """Split ``<source>:<name>``; malformed ids return ``None``."""
    source, sep, name = str(value or '').partition(':')
    if not sep or not source or not name:
        return None
    return source, name


def _usage_dict(value: Any) -> dict[str, bool]:
    raw = value if isinstance(value, dict) else {}
    return {key: bool(raw.get(key)) for key in ('in_filter', 'in_searchfield', 'in_sortfield')}


def _apply_gallery_tier(attr: dict[str, Any], tier: Any, origin: str) -> None:
    overrides = (tier or {}).get('overrides') if isinstance(tier, dict) else None
    if not isinstance(overrides, dict):
        return
    override = overrides.get(attr['id'])
    if not isinstance(override, dict):
        return
    touched = False
    usage = attr['usage']
    for key in ('in_filter', 'in_searchfield', 'in_sortfield'):
        if key in override and override[key] is not None:
            usage[key] = bool(override[key])
            touched = True
    if touched:
        attr['usage_from'] = origin


def _source_enabled(source: str, *tiers: Any) -> bool:
    """Highest tier that mentions a source decides; unmentioned sources are on."""
    for tier in reversed(tiers):
        sources = tier.get('sources') if isinstance(tier, dict) else None
        if isinstance(sources, dict) and source in sources:
            return bool(sources[source])
    return True


def _gallery_tier(value: Any) -> dict[str, Any]:
    """Accept the WeKnora tier shape, ignoring malformed values."""
    if not isinstance(value, dict):
        return {}
    tier: dict[str, Any] = {}
    sources = value.get('sources')
    if isinstance(sources, dict):
        tier['sources'] = {str(k): bool(v) for k, v in sources.items()}
    overrides = value.get('overrides')
    if isinstance(overrides, dict):
        clean: dict[str, dict[str, bool]] = {}
        for attr_id, override in overrides.items():
            if not isinstance(override, dict):
                continue
            fields = {key: bool(override[key]) for key in ('in_filter', 'in_searchfield', 'in_sortfield')
                      if key in override and override[key] is not None}
            if fields:
                clean[str(attr_id)] = fields
        if clean:
            tier['overrides'] = clean
    mode = value.get('mode')
    if mode in (GALLERY_MODE_ALL, GALLERY_MODE_CUSTOM):
        tier['mode'] = mode
    status = value.get('status')
    if isinstance(status, dict):
        clean_status = {str(k): str(v) for k, v in status.items()
                        if str(v) in (GALLERY_STATUS_ON, GALLERY_STATUS_OFF)}
        if clean_status:
            tier['status'] = clean_status
    return tier


def resolve_gallery_config(*, system: Any = None, kb: Any = None, user: Any = None) -> dict[str, Any]:
    """Merge attribute sources with the system -> KB -> user policy tiers.

    The returned shape mirrors WeKnora's ``GalleryResolvedConfig``.  Attribute
    definitions only ever come from a registered source; tiers can only change
    eligibility flags and source visibility, so a stale client cannot invent
    an attribute no pipeline produces.
    """
    system_tier, kb_tier, user_tier = _gallery_tier(system), _gallery_tier(kb), _gallery_tier(user)
    sources: list[dict[str, Any]] = [
        {'id': 'builtin', 'attributes': GALLERY_BUILTIN_ATTRIBUTES},
        {'id': 'system', 'attributes': _system_gallery_attributes()},
    ]
    resolved_sources: list[str] = []
    attributes: list[dict[str, Any]] = []
    for source in sources:
        if not _source_enabled(source['id'], system_tier, kb_tier, user_tier):
            continue
        resolved_sources.append(source['id'])
        for definition in source['attributes']:
            attr = {
                'id': gallery_attr_id(source['id'], definition['name']),
                'source': source['id'],
                'name': definition['name'],
                'type': definition['type'],
                'label': definition.get('label') or definition['name'],
                'description': definition.get('description') or '',
                'usage': _usage_dict(definition.get('usage')),
                'usage_from': 'source',
            }
            if definition.get('values'):
                attr['values'] = [dict(value) for value in definition['values']]
            _apply_gallery_tier(attr, system_tier, 'system')
            _apply_gallery_tier(attr, kb_tier, 'kb')
            _apply_gallery_tier(attr, user_tier, 'user')
            attributes.append(attr)
            if len(attributes) >= GALLERY_MAX_ATTRIBUTES:
                break
        if len(attributes) >= GALLERY_MAX_ATTRIBUTES:
            break
    mode = user_tier.get('mode') if user_tier.get('mode') in (GALLERY_MODE_ALL, GALLERY_MODE_CUSTOM) \
        else GALLERY_MODE_ALL
    status = dict(user_tier.get('status') or {})
    return {'attribute_sources': resolved_sources, 'attributes': attributes, 'mode': mode, 'status': status}


def gallery_eligibility(config: dict[str, Any]) -> dict[str, set[str]]:
    """Attribute ids a client may filter, search and sort on."""
    out = {'filterable': set(), 'searchable': set(), 'sortable': set()}
    for attr in config.get('attributes') or []:
        usage = attr.get('usage') or {}
        if usage.get('in_filter'):
            out['filterable'].add(attr['id'])
        if usage.get('in_searchfield'):
            out['searchable'].add(attr['id'])
        if usage.get('in_sortfield'):
            out['sortable'].add(attr['id'])
    return out


def constrain_gallery_filter(config: dict[str, Any], *, search_in: list[str] | None = None,
                             sort_by: str | None = None,
                             attr_filters: dict[str, list[str]] | None = None,
                             attr_rules: dict[str, dict[str, str]] | None = None) -> dict[str, Any]:
    """Prune a client filter to the contract, mirroring WeKnora's handler.

    Ineligible search/sort fields and filter attributes are silently dropped;
    an empty search list falls back to the service default (caption + OCR).
    """
    eligible = gallery_eligibility(config)
    kept_search = [item for item in (search_in or []) if item in eligible['searchable']]
    kept_sort = sort_by if sort_by and sort_by in eligible['sortable'] else ''
    kept_filters: dict[str, list[str]] = {}
    for attr_id, values in (attr_filters or {}).items():
        if attr_id not in eligible['filterable'] or not isinstance(values, list):
            continue
        clean = [str(value) for value in values if str(value).strip()]
        if clean:
            kept_filters[attr_id] = clean
    kept_rules: dict[str, dict[str, str]] = {}
    for attr_id, verdicts in (attr_rules or {}).items():
        if attr_id not in eligible['filterable'] or not isinstance(verdicts, dict):
            continue
        clean_rules = {str(value): str(verdict) for value, verdict in verdicts.items()
                       if str(verdict) in ('on', 'off')}
        if clean_rules:
            kept_rules[attr_id] = clean_rules
    return {'search_in': kept_search, 'sort_by': kept_sort, 'attr_filters': kept_filters,
            'attr_rules': kept_rules}
