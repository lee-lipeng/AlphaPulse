; AlphaPulse NSIS 安装/卸载钩子：
; - 安装完成前预解压内置便携 Python 后端至 $INSTDIR\runtime 并移除大归档，实现首次启动 0 毫秒解压；
;   覆盖升级时启用 --defer-old-cleanup，旧 runtime 原子更名为 runtime.old.<pid> 并交由新版启动后后台清理，避免阻塞安装进度；
; - 卸载阶段同步清理 $INSTDIR\runtime 及可能残留的 runtime.old.* / runtime.tmp.*，避免卸载残留。

!macro NSIS_HOOK_POSTINSTALL
  DetailPrint "正在部署内置 Python 后端运行环境（仅安装时执行一次，请稍候）..."
  ExecWait '"$INSTDIR\${MAINBINARYNAME}.exe" --prepare-runtime --target "$INSTDIR\runtime" --remove-archive --defer-old-cleanup' $0
  ${If} $0 != 0
    DetailPrint "安装期预解压未完成（退出码 $0），首次启动应用时将自动兜底初始化。"
  ${EndIf}
!macroend

!macro NSIS_HOOK_POSTUNINSTALL
  DetailPrint "正在清理内置 Python 后端运行环境..."
  RMDir /r "$INSTDIR\runtime"
  ClearErrors
  FindFirst $0 $1 "$INSTDIR\runtime.old.*"
  ${IfNot} ${Errors}
    ${DoWhile} $1 != ""
      RMDir /r "$INSTDIR\$1"
      FindNext $0 $1
    ${Loop}
    FindClose $0
  ${EndIf}
  ClearErrors
  FindFirst $0 $1 "$INSTDIR\runtime.tmp.*"
  ${IfNot} ${Errors}
    ${DoWhile} $1 != ""
      RMDir /r "$INSTDIR\$1"
      FindNext $0 $1
    ${Loop}
    FindClose $0
  ${EndIf}
  RMDir "$INSTDIR"
!macroend
