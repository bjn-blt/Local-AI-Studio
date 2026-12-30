"""Prepare inactive queued examples from the connector's canonical template.

This script never connects to n8n or its database. Importing it has no side
effects; run it explicitly to refresh the checked-in workflow JSON files.
"""
from copy import deepcopy
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts/automation'))
from n8n_integration import workflow


def text_speech_transcription():
    """Keep the old example filename, but schedule every stage through Studio."""
    stages = [
        ('Text', 'text', {'prompt': '', 'context': 2048, 'max_tokens': 128}),
        ('Speech', 'tts', "={{ { text: $('Text: Read Studio result').first().json.result.text, voice: 'af_heart', lang: 'en-us', speed: 1, device: 'cuda' } }}"),
        ('Transcript', 'asr', "={{ { input: $('Speech: Read Studio result').first().json.result.result.output, model: 'turbo', language: 'en', device: 'cuda', task: 'transcribe' } }}"),
    ]
    result = workflow()
    result['name'] = 'Local AI Studio - queued text, speech and transcript'
    result['nodes'] = [node for node in result['nodes'] if node['id'] in ('start', 'notes')]
    result['connections'] = {}
    previous = 'Run manually'
    for number, (label, kind, payload) in enumerate(stages):
        stage = workflow(kind=kind, payload=payload if isinstance(payload, dict) else {})
        names = {node['name']: label + ': ' + node['name'] for node in stage['nodes']}

        def rename(value):
            if isinstance(value, dict):
                return {key: rename(child) for key, child in value.items()}
            if isinstance(value, list):
                return [rename(child) for child in value]
            if isinstance(value, str):
                for old, new in names.items():
                    value = value.replace("$('" + old + "')", "$('" + new + "')")
                return value
            return value

        for source in stage['nodes']:
            if source['id'] in ('start', 'notes'):
                continue
            node = rename(deepcopy(source))
            node['id'] = label.lower() + '-' + node['id']
            node['name'] = names[source['name']]
            node['position'][1] += number * 700
            if source['id'] == 'settings' and isinstance(payload, str):
                next(item for item in node['parameters']['assignments']['assignments'] if item['name'] == 'input')['value'] = payload
            result['nodes'].append(node)
        for source, connection in stage['connections'].items():
            if source == 'Run manually':
                continue
            result['connections'][names[source]] = {
                'main': [[{**edge, 'node': names[edge['node']]} for edge in output] for output in connection['main']]
            }
        result['connections'][previous] = {'main': [[{'node': names['Studio settings'], 'type': 'main', 'index': 0}]]}
        previous = names['Read Studio result']
    notes = next(node for node in result['nodes'] if node['id'] == 'notes')
    notes['parameters']['content'] += (
        ' This three-stage example queues text, then speech, then transcription. '
        'Fill the prompt in Text: Studio settings before running. Keep the generated '
        'text within the 1200-character speech limit. Every stage waits for its own '
        'Studio job; no direct model endpoint bypasses the queue. Generated audio is '
        'passed from the registered Studio result, with no fixed input folder.'
    )
    notes['parameters']['height'] = 340
    return result


def examples():
    queued = workflow()
    queued['name'] = 'Local AI Studio - queued modality task'
    content = workflow(kind='pipeline', payload={
        'topic': '', 'scenes': 2, 'preset': 'balanced', 'animate': True, 'music': True,
    })
    content['name'] = 'Local AI Studio - complete animated content studio'
    return {
        'local-ai-pluggable-task.json': workflow(),
        'local-content-studio.json': content,
        'local-queued-task.json': queued,
        'local-text-speech-transcription.json': text_speech_transcription(),
    }


def write_workflows(root=ROOT):
    directory = Path(root) / 'workflows/n8n'
    directory.mkdir(parents=True, exist_ok=True)
    for filename, value in examples().items():
        (directory / filename).write_text(json.dumps(value, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
        print(filename + ': prepared; not imported/executed')


if __name__ == '__main__':
    write_workflows()
