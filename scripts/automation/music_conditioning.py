"""Resolve contradictory instrumental/vocal requests without changing lyric words."""
import re


def conditioning(prompt,lyrics=None,vocal_language='en'):
    original=(lyrics or '').strip()
    sung=bool(re.sub(r'\[[^\]]*\]','',original).strip())
    effective=prompt.strip();changes=[]
    if sung:
        effective=re.sub(r'\b(?:instrumental(?:\s+only)?|(?:no|without)\s+vocals?|vocal[- ]free)\b','',effective,flags=re.I)
        effective=re.sub(r'\s*[,;]\s*[,;]+',', ',effective).strip(' ,;')
        effective=re.sub(r'\s+([,;])',r'\1',effective)
        if effective!=prompt.strip():changes.append('Instrumental-Only Instructions Removed Because Lyrics Were Supplied')
        effective=(effective+'; ' if effective else '')+'Lead vocals singing the supplied lyrics clearly, vocals from the opening, short vocal song'
        formatted=original if re.search(r'\[(?:verse|chorus|intro|bridge|outro|pre-chorus)',original,re.I) else '[Verse]\n'+original
    else:
        formatted=original or '[Instrumental]';vocal_language='unknown'
    return {'mode':'Vocals' if sung else 'Instrumental','requested_prompt':prompt,'effective_prompt':effective,
            'requested_lyrics':original,'effective_lyrics':formatted,'vocal_language':vocal_language,'adjustments':changes}
