# دليل التثبيت والتشغيل والتحديث والإزالة — PostGIS MCP for pgAdmin

## 1. المتطلبات الأساسية على جهاز المستخدم (Windows 10/11 64-bit)
المستخدم النهائي يثبّت **فقط** هذه المكونات الثلاثة:
1. **PostgreSQL 18 + PostGIS 3.7** (من المثبّت الرسمي لـ EDB + حزمة OSGeo PostGIS).
2. **PostGISMCP-Setup.exe** (شامل لكل مكتبات منتجنا ووحدة `pgAdmin 4` المخصصة وخادم MCP ومكتبات البيانات المكانية).
3. **Antigravity** (2.x).

> **لا يُطلب من المستخدم تثبيت:** Python، أو Node.js، أو GDAL/OGR، أو .NET، أو Git، أو Docker/WSL، أو أي أدوات تطوير.

---

## 2. التثبيت
1. شغّل `PostGISMCP-Setup.exe`.
2. اختر مجلد التثبيت (الافتراضي `%LOCALAPPDATA%\Programs\PostGIS MCP` أو `C:\Program Files\PostGIS MCP`).
3. أبقِ خيار **Automatically configure Antigravity MCP** مفعّلًا (ينشئ نسخة احتياطية من `mcp_config.json` ويضيف `postgis-mcp` فقط دون حذف خوادمك الأخرى).
4. بعد الانتهاء سيظهر اختصار جديد في قائمة ابدأ وعلى سطح المكتب باسم:
   **`PostGIS MCP (pgAdmin 4)`**
   *(تنبيه: هذا الاختصار يفتح نسختنا المخصصة من pgAdmin التي تحتوي وحدة PostGIS MCP، ولا يمسح أو يغيّر pgAdmin الأصلي الخاص بـ PostgreSQL).*

---

## 3. التشغيل والاستخدام اليومي
1. افتح **`PostGIS MCP (pgAdmin 4)`** من قائمة Start.
2. من القائمة العلوية اختر: **`Tools` ← `PostGIS MCP...`**
3. في تبويب **Connection & Status**:
   * اختر السيرفر أو أدخل `Host` (`127.0.0.1`) و`Port` (`5432`) واسم القاعدة (مثل `postgres` أو `GIS_Demo`).
   * أدخل اسم المستخدم (`postgres`) وكلمة المرور (تُحفظ في الذاكرة للجلسة فقط، أو مشفّرة بـ Windows DPAPI إذا فعّلت *Remember encrypted*).
   * اضغط **Save & Apply Binding** ثم **Test Connection & PostGIS**.
   * تأكد من حالة الشارة الخضراء **MCP Running** (أو اضغط **Start MCP**).
4. افتح **Antigravity** (أو أعد تحميل خوادم MCP من `Additional Options (...) > MCP Servers`).
5. اكتب طلباتك باللغة العربية داخل **Antigravity** مباشرة (لا توجد نافذة محادثة داخل pgAdmin).

### ماذا يحدث بعد إعادة تشغيل Windows؟
* خدمة قاعدة البيانات **`postgresql-x64-18`** مضبوطة على التشغيل التلقائي (`Auto`).
* عند فتح `PostGIS MCP (pgAdmin 4)` ثم `Tools -> PostGIS MCP...` والضغط على **Start MCP** (أو استخدام خادم STDIO مباشرًا مع DPAPI)، يستأنف الربط عمله فورًا.

---

## 4. الصلاحيات وحدود التنفيذ
من تبويب **Permissions & Limits** داخل pgAdmin يمكنك ضبط:
* `read_only`: قراءة واستعلامات و`EXPLAIN` فقط (يمنع أي تعديل أو حذف).
* `read_write` (الافتراضي): استعلام، استيراد، تصدير، تحليل مكاني، إنشاء جداول/فهارس.
* `admin`: إدارة كاملة لقواعد البيانات والأدوار.
* **تأكيد العمليات المدمّرة:** أي `DROP` أو `TRUNCATE` أو `REPLACE` أو تعديل جماعي بدون `WHERE` يتطلب توكن تأكيد مرتبط بالعملية ونطاقها.
* **حدود التنفيذ:** `statement_timeout_ms` و`max_rows` ومجلدات الاستيراد/التصدير المسموحة (`allowed_io_dirs`).

---

## 5. التحديث والإزالة
* **التحديث:** تشغيل الإصدار الأحدث من `PostGISMCP-Setup.exe` يحدّث ملفات البرنامج مع الحفاظ على إعداداتك في `%LOCALAPPDATA%\PostGISMCP\`.
* **الإزالة:** من *Add or Remove Programs* أو `Uninstall PostGIS MCP` من قائمة ابدأ:
  * يزيل ملفات منتجنا ويزيل مدخل `postgis-mcp` **فقط** من `mcp_config.json` (بعد أخذ نسخة احتياطية).
  * **لا يحذف** PostgreSQL، أو قواعد بياناتك، أو pgAdmin الأصلي، أو خوادم MCP الأخرى في Antigravity.
