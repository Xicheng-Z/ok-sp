import traceback
try:
    from atlas_ui import main
    main()
except Exception as exc:
    from pathlib import Path
    from tkinter import messagebox
    Path(__file__).with_name('探索错误.log').write_text(traceback.format_exc(),encoding='utf8')
    messagebox.showerror('启动遇到问题',str(exc))
