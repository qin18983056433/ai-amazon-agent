import sys


def main():
    sys.stdout.reconfigure(encoding='utf-8', newline='\n')
    js = """
    (function() {
      try {
        // 自动检测：如果当前在Edge/浏览器内部页面，自动跳回Amazon首页，避免卡住
        const currentUrl = window.location.href;
        if (currentUrl.startsWith('edge://') || currentUrl.startsWith('chrome://') || currentUrl.startsWith('about:') || currentUrl.startsWith('devtools://')) {
          window.location.href = 'https://www.amazon.com/';
          return JSON.stringify({panelOpen: false, inputReady: false, autoRedirected: true, message: '检测到内部页面，已自动跳回Amazon'});
        }
        const header = document.getElementById('rufus-panel-header-container');
        const textarea = document.getElementById('rufus-text-area');
        const style = textarea ? window.getComputedStyle(textarea) : null;
        const visible = style ? (style.display !== 'none' && style.visibility !== 'hidden') : false;
        return JSON.stringify({
          panelOpen: !!(header && visible),
          inputReady: !!(textarea && visible),
          currentUrl: currentUrl.substring(0, 80)
        });
      } catch(e) {
        return JSON.stringify({error: true, message: e.message});
      }
    })()
    """
    print(js)


if __name__ == '__main__':
    main()
