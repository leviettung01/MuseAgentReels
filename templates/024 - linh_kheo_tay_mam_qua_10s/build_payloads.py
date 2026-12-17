#!/usr/bin/env python3
import json, sys
from pathlib import Path
base = Path(__file__).resolve().parent
template = json.loads((base / 'template.json').read_text())
topic = json.loads(Path(sys.argv[1]).read_text()) if len(sys.argv) > 1 else json.loads((base / 'topic.example.json').read_text())
anchor_prompt = template['anchor_prompt_template'].format(**topic)
scene_prompt = template['scene_prompt_template'].format(**topic)
anchor_args = {'prompt': anchor_prompt, 'ref_images': [topic['reference_image_url']], 'aspect_ratio': '9:16'}
job_args = dict(template['job_create_defaults'])
job_args.update({
    'job_name': topic['job_name'],
    'anchor_path': '<FILL_FROM_COMPOSE_ANCHOR_PATH>',
    'scenes': [{
        'scene_number': 1,
        'title': topic['job_name'],
        'duration_sec': 10,
        'use_product_ref': False,
        'video_prompt': scene_prompt,
        'subtitle_phrases': [topic['voice_line']],
        'voice_text': topic['voice_line'],
    }],
})
(base / 'anchor-args.json').write_text(json.dumps(anchor_args, ensure_ascii=False, indent=2))
(base / 'job-args.template.json').write_text(json.dumps(job_args, ensure_ascii=False, indent=2))
print('Wrote anchor-args.json and job-args.template.json')
