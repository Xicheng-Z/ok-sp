"""Keep only the game's exposed edges visually still during brief menu alignment."""
from contextlib import contextmanager
from client import gui,api,con,ct,Stop,cv2
from bg_pointer import at_box,move_only,restore,shifted_box,client_point,same_game,covered

@contextmanager
def preserve_game(c,a):
    if covered(c.front):
        yield None
        return
    from PIL import Image,ImageWin
    from os import getpid
    dib=ImageWin.Dib(Image.fromarray(cv2.cvtColor(a,cv2.COLOR_BGR2RGB)))
    def display(h,msg,wp,lp):
        if msg==con.WM_PAINT:
            dc,ps=gui.BeginPaint(h)
            try:dib.draw(dc,(0,0,*c.size))
            finally:gui.EndPaint(h,ps)
            return 0
        if msg==con.WM_MOUSEACTIVATE:return 4
        return gui.DefWindowProc(h,msg,wp,lp)
    wc=gui.WNDCLASS()
    wc.lpszClassName='SilverPagePreview'+str(getpid())
    wc.hInstance=api.GetModuleHandle(None)
    wc.lpfnWndProc=display
    atom=gui.RegisterClass(wc)
    h=None
    try:
        ex=con.WS_EX_NOACTIVATE|con.WS_EX_TOOLWINDOW
        h=gui.CreateWindowEx(ex,atom,'银城助手 · 仅保留游戏画面',con.WS_POPUP,
                             0,0,*c.size,0,0,wc.hInstance,None)
        above=gui.GetWindow(c.hwnd,con.GW_HWNDPREV)
        if not above or above==h:raise Stop('无法确认遮挡次序，不移动游戏')
        gui.SetWindowPos(h,above,0,0,*c.size,con.SWP_NOACTIVATE|con.SWP_SHOWWINDOW)
        gui.UpdateWindow(h)
        if gui.GetWindow(c.hwnd,con.GW_HWNDPREV)!=h:raise Stop('遮挡不完整，未移动游戏')
        yield h
    finally:
        if h and gui.IsWindow(h):gui.DestroyWindow(h)
        gui.UnregisterClass(wc.lpszClassName,wc.hInstance)

@contextmanager
def align(c,a,point):
    c.guard_pointer()
    origin=c.box
    if api.GetSystemMetrics(con.SM_CMONITORS)!=1 or not at_box(c,origin) or ct.windll.user32.IsZoomed(c.hwnd):
        raise Stop('非单屏无边框，未平移')
    if origin!=(0,0,api.GetSystemMetrics(0),api.GetSystemMetrics(1)):
        raise Stop('仅在已校准的单屏全尺寸无边框窗口上测试')
    pixel=client_point(point,c.size)
    target=shifted_box(c.anchor,point,c.size)
    with preserve_game(c,a) as cover:
        def verify():
            if cover:
                if not gui.IsWindowVisible(cover) or gui.GetWindow(c.hwnd,con.GW_HWNDPREV)!=cover:
                    raise Stop('窗口遮挡发生变化，已停止')
            elif not covered(c.front):raise Stop('窗口遮挡已改变')
            if gui.ScreenToClient(c.hwnd,api.GetCursorPos())!=pixel:
                raise Stop('指针位置未重合，已停止')
        try:
            c.guard_pointer()
            move_only(c,target)
            if not at_box(c,target):raise Stop('游戏未到达预期位置')
            c.box=target
            c.placement=verify
            c.guard_pointer()
            yield
        finally:
            c.placement=None
            c.box=origin
            restore(c,origin)
            if same_game(c):c.log('后台游戏窗口已恢复原位')
