---
name: waveform-test
description: 一次调用完成示波器采集或已有波形回放、原生标定、幅度与频率分析，并交付图片、文字说明和 Excel。
---

# 波形测试

用户说“测试波形”“开始捕获”时，调用唯一的 MCP 工具 `run_waveform_test`。未指定输入时直接采集 CH1，默认创建新目录。已有采集可传 csv_file、同帧 screen_file 和 capture_file；已复核的采用值可传 durations_file 与 profile_file。具备终端的客户端也可以执行同一流程 `waveform-test run`。

先保存当前帧。截图可记录完整周期、局部输出或多种输出组合，采集无需等待空隙复现。按[数据规范](../../waveform_test/数据规范.md)核对全帧段序和候选起点前后的幅频特征。局部重复只报告对应组或子段；只有整轮特征复现才报告 T。连续输出可按起扫、包络转折或同一相序复核。没有原生截图的回放会标明采样重绘。

当 status 为 complete，交付 description 及 files 中的标记图、幅频图、说明和 Excel。若 status 为 needs_review，说明 reason，给出 data_directory。存在 observations_file 时，向用户说明“当前帧已保存，整轮 T 未确认”，从该文件读取可见输出区间，结合原图说明局部重复和仍缺少的特征。保留原始证据，禁止通过裁掉矛盾段、调整阈值或指定段数来强行生成周期。

若返回 trend_review，周期已经确认。按列出的段名和幅度或频率复核采用曲线，结合局部补采或经核实的 profile_file 重绘。报告的稳定平台画水平线，扫频和重复包络保留实测形状与次数。窗口抖动和逐间距散点只供复核。
