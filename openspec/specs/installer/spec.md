# installer Specification

## Purpose

Windows 安裝檔：安裝、升級、開機自動啟動與解除安裝。

## Requirements

### Requirement: 升級後自動重開
安裝程式 SHALL 在升級前 Saydown 正在執行時，於安裝完成後重新啟動它。

#### Scenario: 升級後自動重開
- **WHEN** Saydown 開著時安靜安裝新版
- **THEN** 安裝完成後 Saydown 自動開啟並就緒
