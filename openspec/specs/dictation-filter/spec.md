# dictation-filter Specification

## Purpose

過濾 Whisper 在靜音或雜音時編出來的話（幻覺），同時保留使用者真的說的短句。

## Requirements

### Requirement: 短客套話在有人聲時要保留
系統 SHALL 在錄音有明顯人聲時保留「謝謝大家」這類短客套話，只在近乎靜音時當成幻覺丟掉。

#### Scenario: 短客套話在有人聲時要保留
- **WHEN** 使用者清楚說出「謝謝大家」
- **THEN** 貼上「謝謝大家」，不顯示沒有辨識到內容
