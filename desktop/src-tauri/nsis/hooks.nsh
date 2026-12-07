; AlphaPulse NSIS 安装/卸载钩子：
; - 安装完成前预解压内置便携 Python 后端至 $INSTDIR\runtime 并移除大归档，实现首次启动 0 毫秒解压；
; - 卸载阶段同步清理 $INSTDIR\runtime，避免卸载残留。

!macro NSIS_HOOK_POSTINSTALL
  DetailPrint "正在部署内置 Python 后端运行环境（仅安装时执行一次，请稍候）..."
  ExecWait '"$INSTDIR\${MAINBINARYNAME}.exe" --prepare-runtime --target "$INSTDIR\runtime" --remove-archive' $0
  ${If} $0 != 0
    DetailPrint "安装期预解压未完成（退出码 $0），首次启动应用时将自动兜底初始化。"
  ${EndIf}
!macroend

!macro NSIS_HOOK_POSTUNINSTALL
  DetailPrint "正在清理内置 Python 后端运行环境..."
  RMDir /r "$INSTDIR\runtime"
  RMDir "$INSTDIR"
!macroend
