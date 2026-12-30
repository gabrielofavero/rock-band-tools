"""Open a form for converting or inspecting an RB4 save."""

from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[1]))

from shared.launcher import Field, Launcher, cli_script, console_python


if __name__ == '__main__':
    script = HERE / 'rb4_xbox_save_to_ps4.py'
    if len(sys.argv) > 1:
        cli_script(script)
    else:
        app = Launcher('Rock Band 4 Xbox Save to PS4 / PC', [
            console_python(sys.executable), '-u', '-X', 'utf8', str(script),
        ])
        common = [
            Field('Profile file', kind='file', required=True),
            Field('davesave source ZIP', '--davesave-source', kind='file', required=True),
            Field('RB4PC folder', '--rb4pc', kind='folder'),
            Field('LibForge.dll override', '--libforge', kind='file'),
            Field('New output folder', '--output-dir', required=True),
        ]
        app.add_form('Convert', [
            *common,
            Field('PS4 donor override', '--ps4-template', kind='file'),
            Field('Compare with PC save', '--compare-save', kind='file'),
            Field('Install to existing PC save (optional)', '--install-to', kind='file'),
        ], action='Convert and validate')
        app.add_form('Read data only', [
            *common,
            Field('Platform', '--platform', kind='choice', choices=('xbox', 'ps4'), default='xbox'),
            Field('Compare with PC save', '--compare-save', kind='file'),
        ], prefix=('--inspect-only',), action='Export data')
        app.root.mainloop()
