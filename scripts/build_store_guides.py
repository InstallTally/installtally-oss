"""Render the reviewed store guide catalog into public Markdown documents."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
START = '<!-- BEGIN CANONICAL STORE GUIDE -->'
END = '<!-- END CANONICAL STORE GUIDE -->'


def render(guide):
    lines = [START, '', '## Get your own report reader', '', guide['scope'], '',
             f"Guide revision: {guide['revision']}. Official documentation reviewed {guide['source_reviewed_at']}; an authenticated console walkthrough has not yet been verified.", '',
             'These instructions are for actions you perform in your own provider console. The AI does not open it in the existing/guided workflow. Availability of private selection and saved guide progress depends on the installed plugin and server capabilities.', '']
    for step in guide['steps']:
        lines += ['### ' + step['title'], '', step['instructions'], '',
                  '**Expected output:** ' + step['output'], '',
                  '**If you get stuck:** ' + step['recovery'], '',
                  '[Official instructions](' + step['source_url'] + ').', '']
    lines += ['Marking a step done records your confirmation only. A saved reader, verified provider access, imported rows and a later scheduled import remain separate checks.', '', END]
    return '\n'.join(lines)


def main():
    for provider, page in [('app_store','app-store'),('google_play','google-play')]:
        guide=json.loads((ROOT / f'packages/installtally-ai-plugin/guides/{provider}.json').read_text())
        target=ROOT / f'website/src/content/docs/{page}.md'
        content=target.read_text()
        block=render(guide)
        if START in content:
            before, rest=content.split(START,1)
            _, after=rest.split(END,1)
            content=before+block+after
        else:
            content=content.rstrip()+'\n\n'+block+'\n'
        target.write_text(content)


if __name__ == '__main__':
    main()
