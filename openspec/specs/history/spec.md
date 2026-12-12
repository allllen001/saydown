# history Specification

## Purpose

本機歷史紀錄視窗：查看、複製、修改、刪除與復原說過的話。

## Requirements

### Requirement: 刪除歷史紀錄可以復原
歷史紀錄視窗 SHALL 在刪除後提供復原，直到視窗關閉。

#### Scenario: 刪除歷史紀錄可以復原
- **WHEN** 使用者刪除一筆後按復原
- **THEN** 那一筆回到清單原本的位置
