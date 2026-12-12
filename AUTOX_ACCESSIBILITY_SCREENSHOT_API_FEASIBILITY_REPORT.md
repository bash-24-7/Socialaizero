# AutoX Accessibility Screenshot API Feasibility Report

Date: 2026-11-30  
Repository: `/data/data/com.termux/files/home/SocialAI-Zero`  
Device: Redmi Note 9S, Android 13 (SDK 33)  
Runtime: AutoX `org.autojs.autoxjs.v6` 6.5.5  
Scope: read-only feasibility investigation only. **Phase 6 is NOT complete. Shizuku was NOT removed. Phase 7 was NOT started.**

## 1. Feasibility decision

**UNSUPPORTED.**

The device platform and the installed AutoX accessibility service inherit the Android API 30 `AccessibilityService.takeScreenshot()` method, but the installed AutoX service does **not** declare the required `android:canTakeScreenshot="true"` metadata and its runtime capability mask does not contain `CAPABILITY_CAN_TAKE_SCREENSHOT` (`128` / `0x80`).

AutoX does expose the active accessibility service instance through its shipped `auto.service` runtime getter, so a direct Java-object call is technically reachable from AutoX JavaScript. However:

- there is no documented AutoX screenshot API based on `takeScreenshot()`;
- the required capability cannot be added through `setServiceInfo()` because Android only permits dynamically changing event types, feedback type, flags, notification timeout, and package names;
- enabling it would require modifying/repackaging the installed APK or installing/configuring a new accessibility service, both outside the permitted scope;
- privileged/root/Shizuku/rish paths remain prohibited.

Therefore no safe, supported extension exists under the stated constraints. No proof-of-concept was implemented and no screenshot was attempted.

## 2. Safety and preservation summary

- Investigation was read-only with respect to source code, installed APKs, and Android settings.
- Shizuku `moe.shizuku.privileged.api` remained installed. No uninstall, disable, revoke, bypass, or privileged use occurred.
- No Shizuku/rish/root/privileged subprocess transport was used.
- No permission dialog was created, automated, clicked, dismissed, or bypassed.
- No live publication, reservation, reconciliation, lifecycle, counter, or protected publishing-state mutation occurred.
- The production launcher was not invoked.
- No screenshot image was captured or saved.
- No destructive Git operation was performed; nothing was staged, committed, pushed, reset, cleaned, or stashed.
- No publishing readiness or capability gate was modified.
- One temporary read-only AutoX diagnostic script/result was created outside the repository and removed after collection.

## 3. Installed APK evidence

| Item | Evidence |
|---|---|
| Package | `org.autojs.autoxjs.v6` |
| APK path | `/data/app/~~oNsQiQpme9J7zvlG7OxA4g==/org.autojs.autoxjs.v6-nTbBbczbxKyi748kD5APVQ==/base.apk` |
| versionName | `6.5.5` |
| versionCode | `655` |
| APK SHA-256 | `e77a37771eb46fb73d03f8481b1fe274b5827511ed6798e011337058f89147be` |
| Android release / SDK | `13` / `33` |
| Shizuku package | `moe.shizuku.privileged.api` still installed |

The APK was not modified. Manifest parsing and resource-table parsing were performed from a read-only copy of the installed APK bytes.

## 4. Accessibility service declaration and metadata

### Manifest service

The manifest declares:

- class: `com.stardust.autojs.core.accessibility.AccessibilityService`
- permission: `android.permission.BIND_ACCESSIBILITY_SERVICE`
- metadata name: `android.accessibilityservice`
- metadata resource: `0x7f150000`

A read-only AutoX runtime probe resolved `0x7f150000` to:

- `org.autojs.autoxjs.v6:xml/accessibility_service_config`
- resource type: `xml`
- resource entry: `accessibility_service_config`

The installed resource table has compiled XML candidates `res/ZP.xml` and `res/GE.xml` for this resource name. Both decode the same relevant accessibility-service configuration:

| Attribute | Decoded value |
|---|---|
| `description` | resource reference `0x7f1201d6` |
| `accessibilityEventTypes` | `0xffffffff` |
| `accessibilityFeedbackType` | `0xffffffff` |
| `notificationTimeout` | `0` |
| `accessibilityFlags` | `0x7a` |
| `canRetrieveWindowContent` | `true` |
| `canRequestEnhancedWebAccessibility` | `true` |
| `canRequestFilterKeyEvents` | `true` |
| `canPerformGestures` | `true` |
| `canTakeScreenshot` | **absent** |

A raw search of all compiled XML resources in the APK found no `canTakeScreenshot` string. The capability attribute required by Android API 30 is therefore not declared.

### Runtime capability state

A read-only probe inside the installed AutoX runtime reported:

```json
{
  "service_class": "com.stardust.autojs.core.accessibility.AccessibilityService",
  "service_info_class": "android.accessibilityservice.AccessibilityServiceInfo",
  "service_capabilities": 41,
  "service_capability_can_take_screenshot": false
}
```

`41` is `0x29`, consistent with retrieve-window-content (`0x1`), request-filter-key-events (`0x8`), and perform-gestures (`0x20`). The screenshot capability bit `0x80` is absent.

## 5. Android API requirements and failure modes

Android developer documentation for `AccessibilityService#takeScreenshot(int, Executor, TakeScreenshotCallback)` states:

- Added in API level 30.
- Signature: `public void takeScreenshot(int displayId, Executor executor, AccessibilityService.TakeScreenshotCallback callback)`.
- `displayId` must be `Display.DEFAULT_DISPLAY` for the default display.
- `executor` and `callback` cannot be null.
- The service must declare `android:canTakeScreenshot="true"` in its accessibility service meta-data.
- Success is delivered through `AccessibilityService.ScreenshotResult`, which exposes:
  - `getHardwareBuffer()`
  - `getColorSpace()`
  - `getTimestamp()`
- The image buffer can be converted with `Bitmap.wrapHardwareBuffer(HardwareBuffer, ColorSpace)` and the buffer must be closed.
- Failure is delivered through `TakeScreenshotCallback.onFailure(int)` with documented codes including internal error, interval too short, invalid display, invalid window, no accessibility access, and secure window.

Relevant documentation URLs:

- `https://developer.android.com/reference/android/accessibilityservice/AccessibilityService#takeScreenshot(int,%20java.util.concurrent.Executor,%20android.accessibilityservice.AccessibilityService.TakeScreenshotCallback)`
- `https://developer.android.com/reference/android/accessibilityservice/AccessibilityServiceInfo#CAPABILITY_CAN_TAKE_SCREENSHOT`
- `https://developer.android.com/reference/android/accessibilityservice/AccessibilityService.ScreenshotResult`
- `https://developer.android.com/reference/android/accessibilityservice/AccessibilityService.TakeScreenshotCallback`

`AccessibilityServiceInfo#CAPABILITY_CAN_TAKE_SCREENSHOT` is documented as added in API level 30 with value `128` (`0x80`), and `android:canTakeScreenshot` is documented as the metadata attribute controlling it.

## 6. API distinctions

These APIs are not interchangeable:

| API | Mechanism | Consent/capability | Output |
|---|---|---|---|
| `AccessibilityService.takeScreenshot(displayId, executor, callback)` | Accessibility service system call | Requires `canTakeScreenshot` capability in service metadata; no MediaProjection consent dialog | `ScreenshotResult` with `HardwareBuffer`, color space, timestamp |
| AutoX `requestScreenCapture()` / `captureScreen()` | Android MediaProjection | User-visible media-projection consent required; AutoX stores projection state | AutoX image object from screen capture |
| `GLOBAL_ACTION_TAKE_SCREENSHOT` | Accessibility global action | Triggers system screenshot action/UI, not a direct bitmap API | No app-owned bitmap buffer |
| Shizuku/rish/privileged shell screenshot | Privileged execution | Prohibited by task constraints | Not evaluated |

The native accessibility screenshot API would not involve MediaProjection consent **if** the service had the capability, but the installed service does not.

## 7. AutoX compatibility findings

### Installed service method

The read-only AutoX runtime probe enumerated public methods on the live service instance and found exactly one matching method:

```text
public void android.accessibilityservice.AccessibilityService.takeScreenshot(int,java.util.concurrent.Executor,android.accessibilityservice.AccessibilityService$TakeScreenshotCallback)
```

This confirms that the installed runtime's service object inherits the Android API 30 method. It does **not** confirm that the call would succeed.

### Active service exposure

The installed AutoX runtime module `assets/modules/__automator__.js` defines:

```javascript
auto.__defineGetter__("service", function() {
    return runtime.accessibilityBridge.getService();
});
```

The runtime probe confirmed:

```json
{
  "auto_type": "function",
  "auto_waitFor_type": "function",
  "auto_service_type": "object",
  "service_class": "com.stardust.autojs.core.accessibility.AccessibilityService"
}
```

So the active service instance is exposed to AutoX JavaScript through a shipped AutoX runtime interface.

### Supported-interface limitation

No documented AutoX 6.5.5 API was found that wraps or authorizes `takeScreenshot()`. Calling the inherited Android method directly on `auto.service` would rely on a generic Java-object bridge, not a documented AutoX screenshot API, and would still fail because the required capability is absent.

Android documentation states that `setServiceInfo()` can dynamically change only:

- event types
- feedback type
- flags
- notification timeout
- package names

`canTakeScreenshot` is not in that list. Therefore the active AutoX service cannot be upgraded to screenshot capability at runtime through a supported interface.

## 8. Java-bridge feasibility

A Java bridge that merely calls the inherited method on `auto.service` is technically possible from AutoX JavaScript, but it is **not feasible as a working screenshot path** because the service capability is missing.

A working bridge would require one of the following, all rejected:

- modifying or repackaging the installed AutoX APK to add `android:canTakeScreenshot="true"` — prohibited;
- installing or enabling a separate custom accessibility service with the capability — changes device configuration and is outside the scope;
- using Shizuku, rish, root, or privileged shell execution — prohibited;
- modifying Android system settings or security controls — prohibited.

Accordingly, the decision is `UNSUPPORTED`, not `SUPPORTED` and not `POSSIBLE_WITH_DOCUMENTED_EXTENSION`.

## 9. Proof-of-concept status

No proof-of-concept was implemented because feasibility was not established. No screenshot was captured, no file was saved, and no callback success/failure path was exercised.

If the decision were ever `SUPPORTED`, a minimal harmless PoC would need to:

- operate only on a harmless foreground screen;
- use `Display.DEFAULT_DISPLAY`;
- include a unique request ID and timestamp;
- validate callback success and failure codes;
- validate the returned `HardwareBuffer` and color space;
- convert to a bitmap and PNG only in memory/temporary isolated storage;
- validate PNG decode, dimensions, bounded file size, freshness, and request association;
- close the `HardwareBuffer`;
- fail closed on any capability or permission error;
- avoid MediaProjection consent if the native API genuinely permits it.

None of these steps were executed.

## 10. Git and protected-state verification

Protected hashes were unchanged:

| File | SHA-256 | Match |
|---|---|---|
| `output/publishing/publishing_records.json` | `ff55e68ea163398fa4733925463b11208788edc8abdbbf7c2476c3caaa061347` | Yes |
| `output/publishing/publish_reconciliation_records.json` | `63ab7b4d74854c52b1e4ee12128e418abcf126cebf6e6e55978a0459bd4a8362` | Yes |
| `output/publishing/live_publish_reservation_history.json` | `9b138aa4c7521cc47e2673df34312404bb9778ef4db986b54c91281c43416990` | Yes |
| `output/publishing/live_publish_lifecycle.json` | `c85710cfeaa3d53ecacc8a712efb9715ec447dcacb305ecdf585b8d7fb89c828` | Yes |
| `output/publishing/final_publish_reconciliation_summary.json` | `3d0876f461951e7dcb6ef31aca23b4f123001d06d9e7fa23e13f7acb6c2f315c` | Yes |

Git baseline before this report: branch `main...origin/main`, 24 modified and 243 untracked pre-existing entries, 0 staged.  
Git final after creating this report: one additional untracked report file; no source changes and 0 staged entries.

## 11. Files changed

- Added `AUTOX_ACCESSIBILITY_SCREENSHOT_API_FEASIBILITY_REPORT.md`.
- No source code, publishing code, device configuration, installed APK, or protected durable state was changed.
- Temporary device probe files under `Download/socialai_accessibility_api_probe` were removed; final file count was 0.

## 12. Remaining Phase 6 blockers

1. AutoX MediaProjection screenshot permission remains unverified and bridge capture still fails closed with `SCREENSHOT_PERMISSION_REQUIRED`.
2. The native AccessibilityService screenshot path is unsupported on the installed AutoX service because the required metadata capability is absent.
3. No real screenshot has been captured or validated, so screenshot/hierarchy parity remains blocked.
4. Permission and screenshot persistence across script restart, app restart, and reboot remain unproven.
5. Prior Phase B/C/D/E/F validation remains incomplete.
6. Phase 6 must not be declared complete; Shizuku must remain installed; Phase 7 must not begin.

## 13. Recommended next step

Do not implement the accessibility screenshot alternative. Preserve fail-closed screenshot behavior. If screenshot evidence is still required, continue only through the existing user-controlled, documented AutoX/MediaProjection flow with independently verified device evidence, or formally accept that Phase 6 visual evidence remains blocked. Any future custom accessibility service would require a new feasibility and safety decision before any device configuration change.
