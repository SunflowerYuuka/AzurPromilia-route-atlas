"""Desktop palette shared by the map, route editor and settings."""
from tkinter import ttk

PAPER = '#edf4fd'
INK = '#19344f'
MUTED = '#526c88'
LINE = '#aec7df'
BLUE = '#245da0'
NAVY = '#163961'
ICE = '#95dfff'
GOLD = '#ffd482'


def apply_theme(root):
    style = ttk.Style(root)
    style.theme_use('clam')
    root.configure(background=PAPER)
    style.configure('.', background=PAPER, foreground=INK, font=('Microsoft YaHei UI', 10),
                    bordercolor=LINE, focuscolor=BLUE, selectbackground=BLUE, selectforeground='white')
    style.configure('TButton', padding=(8, 4), relief='flat', background='#f8fbff', lightcolor='#f8fbff', darkcolor='#f8fbff')
    style.map('TButton', background=[('disabled', '#e7edf5'), ('pressed', '#bfd7ef'), ('active', '#dbeaff')],
              foreground=[('disabled', '#71859b')])
    style.configure('Accent.TButton', background=BLUE, foreground='white', lightcolor=BLUE, darkcolor=BLUE,
                    font=('Microsoft YaHei UI', 10, 'bold'), padding=(10, 5))
    style.map('Accent.TButton', background=[('disabled', '#d7e4f3'), ('pressed', NAVY), ('active', '#3376b9')],
              foreground=[('disabled', '#5c718a'), ('!disabled', 'white')])
    style.configure('Title.TLabel', foreground=NAVY, font=('Microsoft YaHei UI', 14, 'bold'))
    style.configure('Muted.TLabel', foreground=MUTED)
    style.configure('Card.TFrame', background='white')
    style.configure('TEntry', fieldbackground='white', padding=4)
    style.configure('TCombobox', padding=3, arrowsize=13)
    style.map('TCombobox', fieldbackground=[('readonly', 'white')])
    style.configure('TNotebook.Tab', padding=(10, 5), background='#dce9f7')
    style.map('TNotebook.Tab', background=[('selected', BLUE)], foreground=[('selected', 'white')])
    for widget in ('Listbox', 'Text'):
        for option, value in {'foreground': INK, 'background': 'white', 'selectBackground': BLUE,
                              'selectForeground': 'white', 'highlightColor': BLUE, 'highlightBackground': LINE}.items():
            root.option_add(f'*{widget}.{option}', value)
