# -*- coding: utf-8 -*-
import platform
import re

flags = {'a': '🇺🇸', 'b': '🇬🇧', 'e': '🇪🇸', 'f': '🇫🇷', 'h': '🇮🇳', 'i': '🇮🇹', 'j': '🇯🇵', 'p': '🇧🇷', 'z': '🇨🇳'}

flags_win = {'a': 'american', 'b': 'british', 'e': 'spanish', 'f': 'french', 'h': 'hindi', 'i': 'italian',
             'j': 'japanese', 'p': 'portuguese', 'z': 'chinese'}

voices = {
    'a': ['af_alloy', 'af_aoede', 'af_bella', 'af_heart', 'af_jessica', 'af_kore', 'af_nicole', 'af_nova',
          'af_river', 'af_sarah', 'af_sky', 'am_adam', 'am_echo', 'am_eric', 'am_fenrir', 'am_liam',
          'am_michael', 'am_onyx', 'am_puck', 'am_santa'],
    'b': ['bf_alice', 'bf_emma', 'bf_isabella', 'bf_lily', 'bm_daniel', 'bm_fable', 'bm_george', 'bm_lewis'],
    'e': ['ef_dora', 'em_alex', 'em_santa'],
    'f': ['ff_siwis'],
    'h': ['hf_alpha', 'hf_beta', 'hm_omega', 'hm_psi'],
    'i': ['if_sara', 'im_nicola'],
    'j': ['jf_alpha', 'jf_gongitsune', 'jf_nezumi', 'jf_tebukuro', 'jm_kumo'],
    'p': ['pf_dora', 'pm_alex', 'pm_santa'],
    'z': ['zf_xiaobei', 'zf_xiaoni', 'zf_xiaoxiao', 'zf_xiaoyi', 'zm_yunjian', 'zm_yunxi', 'zm_yunxia',
          'zm_yunyang']
}

if platform.system() == 'Windows':
    available_voices_str = '\n'.join([f'  {flags_win[lang]}:\t{", ".join(voices[lang])}' for lang in voices])
else:
    available_voices_str = '\n'.join([f'  {flags[lang]}:\t{", ".join(voices[lang])}' for lang in voices])



LANGUAGE_SHORT = {'a': 'US', 'b': 'UK', 'e': 'Spanish', 'f': 'French', 'h': 'Hindi', 'i': 'Italian',
                  'j': 'Japanese', 'p': 'Portuguese', 'z': 'Chinese'}
# British first: it's this fork's default.
LANGUAGE_ORDER = ['b', 'a', 'e', 'f', 'h', 'i', 'j', 'p', 'z']


def voice_label(voice):
    """Plain-text label for menus, e.g. 'George · UK male'.
    No emoji flags: some GTK themes draw colour emoji huge inside combo boxes."""
    lang = LANGUAGE_SHORT.get(voice[:1], voice[:1])
    sex = 'female' if voice[1:2] == 'f' else 'male'
    name = voice.split('_', 1)[-1].replace('_', ' ').title()
    return f'{name} · {lang} {sex}'


def voice_labels():
    return [voice_label(v) for code in LANGUAGE_ORDER for v in voices.get(code, [])]


_BY_LABEL = {voice_label(v): v for lst in voices.values() for v in lst}


def voice_from_label(label):
    """Inverse of voice_label; also accepts a bare voice id or the old '<flag> voice' form."""
    label = (label or '').strip()
    if label in _BY_LABEL:
        return _BY_LABEL[label]
    m = re.search(r'\(([a-z]{2}_[a-z0-9_]+)\)$', label)
    return m.group(1) if m else label.split(' ')[-1]
