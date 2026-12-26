# บันทึกเรียนรู้ RetentionOps — 3 พฤศจิกายน 2026

## รอบต่อยอด: events และ point-in-time features

เพิ่ม `events.py` เป็น Module ที่รับ events/วัน freeze/วันที่ source ครอบคลุม แล้วคืน
snapshot กับรายงานคุณภาพ Interface นี้ใช้ร่วมกันระหว่าง pipeline และ independent fixtures
ช่วยเก็บกติกา revision/window/label ไว้จุดเดียวโดยไม่สร้าง Adapter ที่ยังไม่มีงานใช้จริง

ตัวอย่างสำคัญใน `test_events.py`: failed payment เกิด 1 เม.ย. อยู่ใน lookback 90 วัน
ของ cutoff 30 มิ.ย. แต่ถ้า correction ที่รู้ภายใน cutoff แก้วันเกิดเป็น 31 มี.ค.
ต้องนำ revision ใหม่มาใช้ก่อนกรอง window มิฉะนั้นจะเผลอคืนค่า revision เก่าเข้ามานับ
ถ้า correction เพิ่งรู้ 1 ก.ค. ต้องไม่เปลี่ยน snapshot ของ 30 มิ.ย.

วันที่ cutoff ไม่รวมอยู่ใน feature window แต่วันต่ออายุที่ cutoff+30 รวมอยู่ใน label
เพราะเป็นคนละนิยามกัน `available_at` บอกว่าเรารู้ event เมื่อไร ต่างจากวันเกิด event
ส่วน watermark บอกว่าข้อมูลครอบคลุมถึงวันใด จึงจะสรุปว่าไม่มี renewal ได้อย่างมีเงื่อนไข
renewal ที่ส่งมาช้าต้องเลื่อน label availability และอาจไม่ผ่าน embargo ของ cohort ถัดไป
กรณีแก้ไขที่ลบ renewal ออกจากช่วงเวลา (เช่นเปลี่ยน `occurred_at`, `expiry_date` หรือ
tombstone) ก็ต้องเลื่อน availability เช่นกัน เพราะค่าป้าย churn ปัจจุบันอาศัย correction
ที่เพิ่งรู้ หากนับเฉพาะ revision ล่าสุดที่ยังเข้า window ข้อมูลอนาคตจะรั่วเข้าชุด train
โดยไม่เห็นวันแก้ไข จึงเพิ่ม fixture หลาย cohort ที่ให้ `temporal_split` ปฏิเสธกรณีนี้

รัน `retentionops events --customers 650` เพื่อสร้าง raw JSONL → validated features
→ CSV/Parquet → โมเดล/metrics → scores โดย Parquet เก็บวันเป็น DATE ไม่ใช่ข้อความ
raw events กับ feature hash ช่วยตรวจ replay/correction; เป็นข้อมูลจำลองทั้งหมด
เมื่อขยายสู่ GCS/BigQuery จะใช้สัญญาเดียวกัน แต่ยังต้องทดสอบ cloud integration จริง
ไม่สามารถใช้ local Parquet หรือ fake adapter เป็นหลักฐานว่า deploy แล้วได้

## Pipeline แรกที่แยกเป็นขั้นตอนรับเข้าและ replay

ก่อนหน้านี้คำสั่ง `events` สร้างข้อมูลแล้วทำทุกขั้นในคำสั่งเดียว ทำให้ยังไม่เห็นขอบเขต
ของการรับ source จริงในทางปฏิบัติ จึงเพิ่ม `generate-events` สำหรับสร้างไฟล์ JSONL,
`ingest-events` สำหรับรับไฟล์เข้า staging ตรวจ schema/identity/revision/watermark และเก็บ
immutable release, และ `run-events` สำหรับอ่าน release ที่มีอยู่แล้วไปทำ feature, train,
ประเมิน และ publish

manifest ของ event release เก็บ source ID, SHA-256, วันข้อมูลครบ, จำนวนแถว/เหตุการณ์จริง/
ลูกค้า และผล quality gate ก่อน atomic rename ส่วน feature release เชื่อมกลับไปยัง source
ด้วย hash อีกชั้น การรับไฟล์เดิมซ้ำจึงใช้ release เดิม; ไฟล์เสียหรือ quality ไม่ผ่านต้องหยุด
ก่อนปล่อย release ใหม่ การแยกนี้พิสูจน์ local intake/replay ได้ แต่ยังไม่ใช่ GCS object
generation, BigQuery bronze, IAM หรือ Cloud Run integration

ตัวอย่างคำสั่งอยู่ใน README และ `docs/OPERATIONS.md` โดยตั้งใจรับเฉพาะ event contract
สังเคราะห์ การรับ KKBox/ข้อมูลลูกค้าจริงต้องมี schema mapping, สิทธิ์ใช้ข้อมูล, label ที่
ยืนยันได้ และ cloud/account gate ก่อนพัฒนา adapter แยก

งานรอบแรกทำก่อนวันเริ่มตามแผนหนึ่งวัน เป้าหมายคือรันเส้นทางข้อมูลจนถึงหน้าจอให้ได้
พร้อมหลักฐานตรวจสอบ ไม่ใช่ประกาศว่าระบบ cloud หรือโมเดลข้อมูลจริงเสร็จแล้ว

## การรับข้อมูลและสัญญาข้อมูล — `src/retentionops/data.py`

ส่วนนี้สร้าง CSV จำลอง แล้วตรวจ schema, grain, ช่วงค่า และวันพร้อมใช้งานก่อนรับเข้า
เลือก Python/Pydantic เพราะข้อมูลทดลองเล็กและใช้สัญญาเดียวกับ API ได้ ส่วนการประมวลผล
ข้อมูลขนาดใหญ่จะใช้ Polars/PyArrow/SQL เมื่อมีงานนั้นจริง ข้อมูลออกเป็น snapshot ที่ผ่าน
การตรวจและ release ตาม SHA-256; รัน `retentionops all` และทดสอบด้วย `tests/test_data.py`

ตัวอย่าง: ลูกค้าเดียวกัน ณ 30 มิ.ย. ต้องมีแถวเดียว ถ้ารู้ข้อมูลแก้ไขวันที่ 1 ก.ค. จะใช้ทำนาย
ที่ cutoff 30 มิ.ย. ไม่ได้ แม้ event จะเกิดก่อนหน้านั้น การดูเฉพาะ event time จึงไม่พอ
NaN, Infinity, label ยังไม่ครบเวลาและ header แปลกต้องหยุดงานแทนการทิ้งเงียบ ๆ

ข้อแลกเปลี่ยน: snapshot ปัจจุบันมีค่า feature ที่จำลองขึ้นและวันที่ประกอบ การตรวจวันที่
ไม่ได้พิสูจน์ว่า feature คำนวณจาก event ถูกจริง งานถัดไปต้องมี event fixtures อิสระ
เมื่อขึ้น cloud จะเก็บ raw แบบ immutable ใน GCS และตรวจจำนวนแถวก่อนโหลด BigQuery

## การแบ่งเวลาและ baseline — `src/retentionops/training.py`

ใช้ มิ.ย.–ก.ค. ฝึก, ส.ค. validation, ก.ย. test เพื่อให้การประเมินเลียนแบบการเดินเวลา
label ของ ก.ค. พร้อมวันที่ 30 ส.ค. จึงใช้ฝึกก่อน cutoff ส.ค. ได้ ส่วน label ส.ค. พร้อม
30 ก.ย. ตรง cutoff test พอดี กติกาปัจจุบันเป็นระดับวันและยอมให้วันเท่ากัน
StandardScaler เรียนค่าเฉลี่ยจาก train เท่านั้น; ห้ามเห็น validation/test ตอน fit

เลือก Logistic Regression เพราะอธิบายง่ายและเป็นฐานให้ LightGBM เปรียบเทียบภายหลัง
constant-prior baseline ทำนายทุกคนด้วยอัตรา churn ของ train ช่วยดูว่าโมเดลมีประโยชน์
เกินการเดาค่าคงที่หรือไม่ AP เหมาะกับการจัดอันดับเมื่อ positive น้อย; Recall@10%
ถามว่าเมื่อทีมติดต่อลูกค้าได้สิบเปอร์เซ็นต์ จะครอบคลุมผู้ churn กี่ส่วน Brier/log loss
ช่วยดูคุณภาพ probability และ calibration bins เปรียบเทียบค่าทำนายกับสัดส่วนจริง

รัน `pytest tests/test_pipeline.py` เพื่อตรวจ scaler, chronology และคะแนนจากโมเดลที่บันทึก
ความล้มเหลวสำคัญคือ cohort มี class เดียว, label ยังไม่พร้อม, tune ด้วย test หรือเอา
คะแนน synthetic ไปอ้างผลลูกค้าจริง ลูกค้าซ้ำข้ามเดือนได้ จึงไม่ใช่การทดสอบลูกค้าใหม่
เมื่อขยายระบบให้ฝึกเป็น Cloud Run Job และใช้ validation เลือก candidate ก่อนเปิด test

## Day 2: ขอบเขต GCS และ BigQuery แบบไม่สร้างทรัพยากร — 4 พฤศจิกายน 2026

เพิ่ม `cloud.py` และคำสั่ง `retentionops publish-gcp` เพื่อย้าย release ที่ผ่าน local
contract ไปยัง GCS และ BigQuery ได้อย่างชัดเจน การทำเป็นคำสั่งแยกทำให้ `events`, training
และ API ยังรันได้โดยไม่ต้องติดตั้ง Google SDK หรือใช้ credentials คำสั่ง cloud ต้องระบุ
bucket/table/location และขีดจำกัด byte เอง อีกทั้งยืนยันว่า bucket/table มีอยู่แล้ว จึงไม่
สร้างทรัพยากร, เปลี่ยน IAM หรือเปิด billing อัตโนมัติ

GCS รับ `events.jsonl` ตาม byte เดิม, `manifest.json` และไฟล์ bronze แยกต่างหากที่เติม
source release ID, raw SHA-256, watermark และ hash ต่อ event การเขียนแต่ละ object ใช้
`if_generation_match=0`; ถ้ามี object เดิมจะอ่าน metadata และเนื้อหากลับมาตรวจ checksum
ก่อนใช้ generation เดิมได้ Bucket ต้องเปิด Object Versioning, uniform bucket-level access,
Public Access Prevention และอยู่ location เดียวกับ BigQuery การดาวน์โหลด object ตอนตรวจ
replay ช่วยยืนยัน bytes จริง แต่ทำให้มี network read เพิ่ม จึงจำกัดขนาดรวมด้วย
`--max-upload-bytes`

BigQuery ปลายทางต้องเป็น native table ที่ partition ด้วย `complete_through` และ cluster
ด้วย `source_release_id,event_id` ตัวโหลดส่ง schema ชัดเจน พร้อม `CREATE_NEVER` และ
`WRITE_APPEND` จะอ่านผล query ของ release กลับมาเทียบ typed fields, event-revision keys,
event hashes และ lineage ทีละแถวกับ source ที่ตรวจสอบแล้ว ทั้งก่อนตัดสิน replay และหลังเขียน
ใช้ job ID ที่ผูก release, destination และ GCS URI เพื่อไม่ให้การ
ส่ง request ซ้ำ append ซ้ำ ถ้า job ล้มเหลวชัดเจนจะลองได้ไม่เกินสาม job ID ที่คาดเดาได้
แต่ถ้าสถานะไม่แน่ชัดจะหยุดให้ตรวจสอบก่อน แต่ละ query ถูกจำกัดด้วย
`--max-query-bytes`

ทดสอบด้วย `pytest tests/test_cloud.py` ซึ่งใช้ fake GCS/BigQuery clients ครอบคลุม upload
ใหม่และ replay, byte/metadata conflict, bucket security, table contract, create-never,
row/field reconciliation, job ID conflict และ retry หลังยืนยัน failure Tests พิสูจน์ protocol
ใน process เท่านั้น ไม่ได้พิสูจน์ credentials, IAM, region จริง, quota, cloud billing หรือ
การเชื่อมต่อ GCP; ยังไม่มี account จึงยังไม่ได้รันคำสั่ง `publish-gcp`

เมื่อเตรียมใช้จริง ให้ตรวจ budget/rights/region/cleanup ตาม issue #2 ก่อน แล้วติดตั้ง
`requirements-cloud.lock`, ตั้ง ADC และสร้าง bucket/dataset/table ด้วยขั้นตอนที่เจ้าของ
อนุมัติ รายละเอียด schema, SQL template, คำสั่ง, recovery และข้อจำกัดอยู่ใน
`docs/CLOUD_INGESTION.md` หากขนาดข้อมูลโตขึ้น ควรวัดขนาดอัปโหลดและผล query จริงก่อน
ปรับ cap หรือเพิ่ม staging/job orchestration; ห้ามขยายสิทธิ์หรือสร้างทรัพยากรจากโค้ดนี้เอง

## การทำซ้ำและ model version — `src/retentionops/pipeline.py`

เวอร์ชันไม่ได้ขึ้นกับข้อมูลอย่างเดียว แต่รวม code, feature schema, config, Python,
package versions และวัน freeze ด้วย เช่นแก้ C ของ Logistic Regression ต้องได้ model
identity ใหม่ แม้ CSV เดิม model checksum บอกว่าไฟล์ที่เก็บยังตรงกับ manifest หรือไม่
รอบเดิมที่รันซ้ำจะใช้ manifest เดิม รวม timestamp เดิม เพื่อไม่ปลอมว่าฝึกใหม่แล้ว

ข้อมูลเข้าเป็น snapshot ที่ตรวจแล้ว ข้อมูลออกคือ model.joblib, manifest และ scores
รัน CLI สองครั้งแล้วทดสอบว่าแถวไม่เพิ่ม การเสียหายของ artifact ต้องหยุดแทน overwrite
joblib สามารถรันโค้ดตอนโหลดได้ จึงโหลดเฉพาะไฟล์ที่เราสร้างและเชื่อถือ; API ไม่โหลดโมเดล
ข้อจำกัดคือรองรับ writer เดียวต่อ root และยังไม่มี remote registry/MLflow เมื่อขึ้น GCS
ต้องรักษา immutability, checksum และเส้นทาง promotion/rollback ที่ชัดเจน

## Atomic publication — `src/retentionops/storage.py`

SQLite เหมาะกับ demo เพราะไม่ต้องมี server หรือ credentials เก็บ release กับ predictions
แล้วเปลี่ยน active pointer ใน transaction เดียว ถ้าแถวสุดท้ายมี probability=2 งานต้อง
rollback ทั้งชุด ผู้ใช้ยังอ่านชุดล่าสุดที่ถูกต้อง ไม่ควรเห็น manifest ใหม่กับ scores เก่า

API อ่านหนึ่ง transaction และกรอง model_version เสมอ มิฉะนั้นรัน 150 คนแล้ว 200 คน
อาจแสดงปนกันเป็น 350 คน คีย์จริงคือ model × customer × cutoff; รันซ้ำไม่เพิ่มคีย์
ทดสอบด้วย `test_failed_transaction_rolls_back` และ `test_different_sources_are_isolated`
SQLite ไม่ใช่ warehouse production; เมื่อย้าย BigQuery ต้องออกแบบ staging/publish,
MERGE และตาราง release ให้รักษาความหมายเดียวกัน พร้อมตรวจจำนวนและต้นทุน query

## API และหน้าจอ — `src/retentionops/api.py`, `dashboard.html`

FastAPI อ่านเฉพาะผลที่ materialize แล้ว จึงไม่ฝึกโมเดลทุกครั้งที่เปิดหน้าเว็บ Pydantic
ระบุ field/ช่วงค่าให้ OpenAPI และตรวจ response ได้ `/health` หมายถึง process อยู่
ส่วน `/ready` ตรวจว่ามี publication ที่จำนวนแถวสอดคล้องกัน ไม่ได้แปลว่าข้อมูลสดวันนี้

รัน Uvicorn ตาม README และ `pytest tests/test_api.py` หน้าจอ fetch overview/risk จริง
แล้วสร้าง DOM ด้วย textContent เพื่อไม่เอาข้อมูลไปเป็น HTML ต้องแสดง loading, error,
retry และ provenance หากมีการเปลี่ยน publication ระหว่างสอง request ให้ retry
หน้า smoke นี้ยังไม่ใช่ Next.js product UI และไม่มี auth จึงเปิดเฉพาะ loopback
cloud ต้องมีสิทธิ์อ่าน governed views, จำกัด query bytes และทดสอบปฏิเสธคนไม่มีสิทธิ์

## CI และวิธีทำงานร่วมกัน — `.github/workflows/ci.yml`

Issue กำหนดขอบเขต/เกณฑ์ผ่าน → feature branch มีการแก้ไข → PR แสดงผลตรวจ → มนุษย์ review
ก่อน merge CI ติดตั้ง dependency ที่ pin พร้อม hash, รัน lint/test/pipeline/HTTP และ
container path โดยไม่ใช้ cloud credentials การมี YAML ยังไม่แปลว่า CI ผ่าน ต้องดู run จริง

requirements.lock ทำให้เลือกเวอร์ชันซ้ำได้ ส่วน hash ตรวจไฟล์ดาวน์โหลด ไม่ใช่การรับรองว่า
package ไม่มีช่องโหว่ จึงมี pip-audit อีกชั้น ความล้มเหลวจาก network ต้องระบุว่าตรวจไม่ได้
การ ignore Kit กับ data ป้องกันการ add โดยไม่ตั้งใจ และ tracked-file guard ตรวจซ้ำก่อน push
branch protection/Project board เป็นสถานะที่ต้องตรวจจาก GitHub ไม่ควรแต่งหลักฐาน

ขั้นถัดไปคือ review หลักฐาน Day 1 แล้วสร้าง event-derived features และ cloud plan ที่มี
ขอบเขต ค่าใช้จ่ายและ cleanup ชัดเจน ก่อนขออนุมัติสร้างทรัพยากรที่มีค่าใช้จ่าย

## รอบต่อยอด: analyst workspace, API contracts และ job publication

`serving.py` อ่าน Overview/Risk/Cohorts/Model status ภายใน transaction เดียวและคืน
`Workspace` ที่มี model version สอดคล้องกันทั้งชุด ช่วยตัดปัญหาอ่านสี่ endpoint ระหว่าง
มีการ publish แล้วได้ข้อมูลปนคนละเวอร์ชัน ตัวกรองเป็น query parameters ที่ validate แล้ว
และ SQL bind values เสมอ ไม่ต่อข้อความผู้ใช้เป็น SQL รายละเอียดลูกค้า pin model version
จึงไม่กระโดดไปใช้ผลชุดใหม่ขณะเปิด dialog

เพิ่ม feature snapshots ที่ grain model × customer × cutoff และตรวจคีย์ที่เชื่อมกับ scores
การนับแถวเท่ากันยังไม่พอ เช่นแทน ID ลูกค้าหนึ่งรายด้วย ID ใหม่ จำนวนเท่าเดิมแต่ join ไม่ครบ
publisher ต้อง reject และ readiness ต้องไม่ผ่าน หลักฐานอยู่ใน `tests/test_workspace.py`
`runs.py` บันทึก job attempts จริง โดย successful state commit พร้อม publication ส่วน
exception บันทึก failed แล้วเก็บ active result เดิม การหยุด process แบบ kill ยังต้องดู
run ที่ค้าง running และ replay ด้วยผู้ปฏิบัติ ไม่ใช่อ้างว่าเป็น durable cloud orchestration
API `/api/v1/jobs` อ่านประวัติ attempt ได้แยกจาก active publication เพื่อให้ผู้ใช้เห็น
ความล้มเหลวครั้งแรกตอนยังไม่มี release; หน้า error จะบอกสถานะ publication จากข้อมูลนี้

Next.js อยู่ใน `apps/web/` ใช้ TypeScript, React และ CSS ที่ควบคุมจาก tokens เดียว
เลือกเพราะเหมาะกับ UI หลายหน้าที่เชื่อม typed backend และสร้าง production container ได้
ข้อมูลเข้าเป็น workspace JSON ผ่าน same-origin proxy; ข้อมูลออกเป็นตัวกรอง ตาราง กราฟ
cohort และ lineage ที่อ่านได้ ไม่มีการฝึกโมเดลจากการเปิดเว็บ ไม่มีการประเมิน uplift
API URL อยู่ฝั่ง server และ proxy อนุญาตเฉพาะ path ที่กำหนด ไม่รับ URL ปลายทางจากผู้ใช้

สัญญาเริ่มที่ Pydantic → OpenAPI → schema types ของ frontend ผ่าน `export_contracts.py`
ตัว exporter รองรับ primitives, enums, arrays, objects, unions และ local references ที่ใช้จริง
ถ้ามี schema construct ใหม่ที่ไม่รองรับจะหยุด generation ให้เพิ่ม test ก่อน ไม่ปล่อยชนิด
ข้อมูลผิดเงียบ ๆ Runtime response validation ยังอยู่ที่ FastAPI; TypeScript ไม่ใช่ runtime validator

รัน `npm run lint`, `npm run typecheck`, `npm run build` ใน apps/web และทดสอบด้วย
`npm run test:e2e` หลัง activate Python venv Browser tests ใช้ production standalone server
กับ API และ pipeline จริงของ fixture 150 ลูกค้า ตรวจตัวเลขจาก API, filter, pagination,
model pinning, loading/error/retry, mobile overflow, keyboard และ axe accessibility
ในงานทดสอบพบว่า hint ของ metrics ต้องอยู่ภายใน dd และชื่อที่ screen reader อ่านต้องมี
ข้อความที่มองเห็นของปุ่มกราฟ ตารางที่เลื่อนแนวนอนต้องมี keyboard focus target ด้วย

ข้อแลกเปลี่ยน: UI ใช้ workspace response เดียวและ client interactions ที่ไม่มี chart library
เหมาะกับข้อมูลทดลองขนาดนี้; ขยายจริงควร materialize/cache governed warehouse summaries
แทน scan JSON ทุก request ส่วน job และ SQLite เป็น local implementation ที่รัน writer เดียว
เมื่อขึ้น GCP ต้องเปลี่ยน storage/identity และทดสอบ integration/rollback/cost จริง
บัญชี GCP ยังไม่ได้สมัคร จึงเตรียมแผนทรัพยากรกับคู่มือโดยไม่มีการ provision หรือเปิด billing

## 4 พฤศจิกายน — เปรียบเทียบ LightGBM โดยไม่แตะ test ตอนเลือก

เพิ่ม LightGBM แบบ CPU deterministic และ grid ที่กำหนดไว้สามชุด โดย fit candidate จาก
train cohorts เท่านั้น แล้วใช้ validation average precision เลือกทั้ง model family และ
parameters ถ้าคะแนนเสมอกันจะคง Logistic Regression ก่อน จากนั้น freeze ผลเลือกแล้วจึงวัด
test ของโมเดลที่เลือกและ reference ที่ยังไม่ซ้ำกับตัวเลือก: constant-prior เสมอ และ
Logistic Regression เมื่อ LightGBM ชนะ
ไม่มีการเอา validation มารวม train ซ้ำ และไม่ประเมิน LightGBM ที่แพ้บน test

ทดสอบ leakage seam ด้วยการกลับ label ของ test cohort ทั้งชุดโดยยังมีสอง class: selection,
validation metrics และ probability ที่โมเดลทำนายต้องเหมือนเดิม เพิ่มอีกเส้นทางทดสอบว่า
joblib artifact ให้คะแนนตรงกับ SQLite และ rerun ใช้ model version/checksum เดิม พร้อมมีหนึ่ง
แถวต่อ model × customer × cutoff ใน storage เดิม การ publish ยังใช้ transaction เดิม
และ API overview อ่าน metric ของโมเดลที่ active ส่วน manifest รุ่นเก่าที่ไม่มี key ใหม่ยัง
อ่าน Logistic Regression ได้

หลักฐานรัน 650 customers วันที่ 4 พ.ย. บน snapshots และ event-derived synthetic data เลือก
Logistic Regression ทั้งคู่ ค่า validation AP ของ events คือ LR 0.3093 เทียบ LightGBM สามชุด
0.2984, 0.2948 และ 0.3022 ส่วน event-derived test AP คือ 0.2515 เทียบ constant-prior
0.1600; Brier 0.1317, ROC-AUC 0.6780 และ Recall@10% 0.1827 ตัวเลขนี้ตรวจเส้นทางและ
วิธีประเมินบนข้อมูลจำลองเท่านั้น ไม่ใช่ KKBox, ลูกค้าจริง หรือหลักฐาน campaign uplift

เก็บ candidate result, config ที่เลือก, source/feature/code/dependency identity, seed และ
model checksum ใน immutable local manifest แทนการเพิ่ม MLflow ในงานขนาดนี้ งาน batch บน
Cloud Run/BigQuery ยังติด issue #2 และไม่ถือว่าผ่านจากการทดสอบ local

### ตรวจ test seams ของ LightGBM และการ publish

ยืนยันขอบเขตผ่าน public API สองจุด: `train_selected` และ `run_pipeline`/`publish` โดยไม่
mock estimator ภายใน การกลับ label ของ test cohort ต้องคง candidate, parameters และ
probability ที่เลือกไว้ ส่วนการกลับ label ของ validation cohort เปลี่ยน candidate และ
parameters ได้ตาม AP สูงสุดของ validation พร้อมยืนยันว่า test metrics ยังสะท้อน label ที่
ใช้ประเมิน

ที่ปลายทาง `run_pipeline` ต้อง batch-score จาก model artifact ที่เลือกจริง และ replay ต้อง
คงแถวเดิมทุกคอลัมน์ภายใต้ key model × customer × cutoff โดยไม่เพิ่ม key ซ้ำ เพิ่ม guard
ที่ `publish` ให้ปฏิเสธ payload คะแนนที่ขัดกับ immutable model release; transaction ต้อง
rollback และรักษาทั้งคะแนนเดิมกับ active release ก่อนหน้า

หลักฐานรอบนี้อยู่ใน `docs/evidence/ML_TEST_SEAMS_2026-11-04.md` ผลทั้งหมดเป็น synthetic
และ local; ไม่ใช่ผล KKBox, cloud integration หรือ production release evidence

## 7 พฤศจิกายน — ทบทวน Day 1–4 ก่อนเริ่ม API slice

ตรวจแผนกับ PR และรันซ้ำใน temporary roots: Day 1–4 ผ่านในขอบเขต synthetic/local ได้แก่
81 tests, Ruff check/format, snapshot/event pipeline, การรับ event แยกขั้นและ replay ซ้ำ
โดยได้ source release/model version เดิมและคะแนน 650 แถวที่ customer key ไม่ซ้ำ API
health/ready/overview/risk ผ่านใน TestClient ส่วน `/api/v1/model-status` ยังไม่มีใน branch
ที่ checkout อยู่และเป็นจุดเชื่อมของ API/dashboard slice ถัดไป

ยืนยันซ้ำว่า label ทั้งสองเส้นทางยังเป็นข้อมูลจำลอง: snapshot ใช้ seeded draw ส่วน event
นับการไม่ต่ออายุในช่วง 30 วันหลัง scheduled expiry ไม่มีแหล่ง ground-truth ที่ได้รับอนุญาต
สิทธิ์ KKBox หรือบัญชี GCP ที่ยืนยันแล้ว จึงห้ามอ้างผลลูกค้าจริงหรือการ deploy

หน้า Next.js สี่มุมมองอยู่ใน PR #9 และ CI browser ผ่าน แต่ PR ยังไม่ merge และหน้า
Data & model แสดง lineage/run history ไม่ใช่ telemetry ของ infrastructure การรวมกับ
LightGBM branch ยังมี conflict ใน API/pipeline/storage/docs; รายละเอียดและข้อจำกัดรอบนี้
บันทึกไว้ที่ `docs/evidence/DAYS1_4_REAUDIT_2026-11-07.md` การตรวจ pip-audit บนเครื่อง
ติด DNS ไป PyPI แต่ CI ล่าสุดผ่านขั้นตอน audit แล้ว

## 7 พฤศจิกายน — รวม API กับ System dashboard ที่ตรวจสถานะได้จริง

รวม analyst workspace เข้ากับ pipeline ล่าสุดและแก้จุดที่หน้าเดิมระบุ Logistic Regression
ตายตัว ตอนนี้ overview, model status, customer detail และหน้า System อ่าน model family,
candidate/config และ validation AP จาก manifest ของโมเดลที่เลือก รวมถึงกรณี LightGBM
คะแนนและ feature snapshots ของ release เดิมห้ามเปลี่ยน; exact replay ผ่าน แต่ payload
ที่ขัดกันต้อง rollback และคง active release ก่อนหน้า

หน้าแรกเป็น System dashboard แล้ว โดยแสดงผัง source → features → selected model → scores
→ API พร้อม source/label provenance, checksum และประวัติ stage จริง แยกเวลาเช็คสถานะออก
จาก historical cutoff และ source watermark ข้อมูลในเครื่องยังเป็น synthetic ทั้งหมด
ส่วน GCP กับ authentication แสดงตามสถานะที่ยังไม่ตั้งค่า

พบจาก review ว่าถ้า Compose รอ `/ready` ก่อนเปิดเว็บ ผู้ใช้จะดูรันแรกที่ล้มเหลวไม่ได้
จึงเปลี่ยน healthcheck ให้ดู liveness และ System status ส่วน `/ready` ยังคุมว่าคะแนนพร้อม
อ่านหรือไม่ ทดลอง volume ว่างแล้ว web/API healthy, failed intake มองเห็นได้และ readiness
เป็น 503 จากนั้น pipeline สำเร็จ 650 คะแนนและ readiness เป็น 200 โดย failure เดิมยังอยู่
source generation/intake บันทึกผลหลัง output/validation; model success commit พร้อม scores
ใน transaction เดียว เป็นคนละขอบเขต commit ที่ต้องอธิบายให้ชัด

ผลรอบสุดท้าย: local smoke ผ่าน 111 tests, browser ผ่าน 20 tests รวม Axe และ mobile,
production build/typecheck/lint ผ่าน และ pip-audit/npm audit ไม่พบช่องโหว่ที่รู้จัก
เก็บภาพหน้า System และหลักฐานจริงไว้ใน
`docs/evidence/SYSTEM_WORKSPACE_2026-11-07.md` งานนี้ติดตามด้วย issue #16 และยังต้อง human
review ก่อน merge; source rights/cloud release gates ยังเปิดอยู่

# 2026-11-08 — ป้องกันข้อมูลเผยแพร่เสียและซ้อมกู้ระบบในเครื่อง

ตรวจขอบเขตที่ชุดทดสอบเดิมยังไม่ครอบคลุม: การสร้าง source ห้ามเขียนทับไฟล์เดิมหรือ
release ที่จัดเก็บไว้, วัน completeness ต้องครอบคลุม evaluation freeze และคะแนนทุกแถว
ต้องตรง cutoff ของ manifest ก่อน API ให้บริการ เมื่อข้อมูลไม่สอดคล้องระบบต้องปฏิเสธ
แทนการแสดงผลที่คลาดเคลื่อน

ซ้อมด้วยข้อมูล synthetic จาก release A ไป B จากนั้นจำลอง source ผิดพลาดและตรวจว่า B
ยังให้บริการ ก่อน replay กลับ A พร้อมตรวจคะแนน features, API และประวัติการรัน รายละเอียด
และขอบเขตอยู่ใน `docs/evidence/PUBLICATION_INTEGRITY_2026-11-08.md` การทดสอบนี้ยังไม่ใช่
การกู้คืน GCP หรือการยืนยันผลกับข้อมูลลูกค้าจริง

# 2026-11-08 — ตรวจซ้ำ publication และสถานะงานที่ถูกขัดจังหวะ

การตรวจแยกด้านมาตรฐานและข้อกำหนดพบว่า path ที่มี `~` ถูกตรวจคนละรูปกับที่ใช้เขียนจริง
จึงแก้ให้ขยาย path ครั้งเดียวและยังปฏิเสธ symlink ที่ปลายทาง พร้อมเพิ่มตัวกรอง cutoff
ใน query ภาพรวมและชุดทดสอบกรณี path ชี้เข้าพื้นที่เก็บ release

เมื่อ Python รับ `KeyboardInterrupt` หรือ `SystemExit` ระบบบันทึกชนิดเหตุและส่ง exception
เดิมต่อ โดยไม่เปลี่ยนงานที่ commit สำเร็จแล้ว ส่วน SIGKILL อาจทิ้งสถานะ running ไว้ จึง
แสดงว่าเป็นสถานะล่าสุดที่บันทึก ไม่ใช่หลักฐานว่า process ยังทำงานอยู่ รายละเอียดการทดสอบ
และขอบเขตอยู่ใน `docs/evidence/INTERRUPTION_AUDIT_2026-11-08.md`

## 2026-11-20 — data quality และ AI ที่ไม่ต้องใช้ API key

เพิ่มข้อมูลคุณภาพจาก active release ให้ System dashboard: แยก snapshot กับ event-derived,
ตรวจ source coverage/label maturity, reconcile feature rows กับ scored rows และแสดง mature
cohort denominators พร้อม holdout AP, constant-prior reference, Brier และ Recall@10% คำอธิบาย
แยกจาก readiness/freshness SLA และย้ำว่าเป็น historical synthetic evidence

เพื่อให้ใช้งาน AI ได้โดยไม่มีบัญชีหรือ hosted credits เลือก Ollama รัน Qwen3 4B instruct บน
Mac แทนบริการ API แบบคิดค่า inference โมเดลถูกเก็บใน Ollama directory นอก repository และ
เรียกเฉพาะ loopback เมื่อสั่งจากหน้า System ข้อมูลเข้าโมเดลเป็น allowlisted aggregate เท่านั้น;
output เป็น observation/next-step IDs และ API สร้างข้อความจาก release ที่ตรวจแล้ว การไม่มี
Ollama หรือ model ไม่ขวาง dashboard

การตรวจอิสระแนะนำให้ตรึง Host ของ route เพิ่มเติมเพื่อรับมือ DNS rebinding จึงเพิ่ม allowlist
loopback ports ที่ใช้จริงและ regression test ต่อมา E2E พบปัญหาโครงสร้าง definition list กับ
ตารางเลื่อนที่ยังเข้า keyboard ไม่ได้ จึงปรับ semantic markup และรัน browser suite ซ้ำผ่าน
รายละเอียด checks, ผล inference จริงในเครื่อง และขอบเขตการอ้างอิงอยู่ใน
`docs/evidence/ROP-016_2026-11-20.md` ผลทั้งหมดใช้ข้อมูล synthetic; ยังไม่ใช่ผล KKBox,
cloud/production deployment, campaign uplift หรือ business outcome

## 2026-11-22 — ซ้อม replay จาก source และทดสอบปุ่ม AI ผ่านเว็บจริง

ซ้อม pipeline ใน root ชั่วคราวจากไฟล์ synthetic สองชุด ตรวจว่า ingest ซ้ำใช้ source release
เดิม การ publish คะแนนซ้ำคงข้อมูลเดิม และ replay สลับ release กลับได้ หลังรันด้วย source
ที่ไม่มีอยู่ ระบบบันทึก failure และยังเสิร์ฟคะแนนจาก release ล่าสุดที่ผ่านการตรวจ

การกด Generate insight ผ่าน Chromium พบว่า Next.js แปลง loopback URL ภายในเป็น
`localhost` ทำให้ผู้ใช้ที่เปิดด้วย `127.0.0.1` ได้ 403 แก้ให้เทียบ Origin กับ Host ที่ผ่าน
allowlist แล้ว และเพิ่มเทสต์ที่ผ่าน Next.js ไปถึง FastAPI ทดสอบ Qwen3 ในเครื่องผ่านปุ่ม
เดียวกันได้ผลที่ตรงกับ release ในหน้า System

ปรับ smoke script ให้ส่ง `--root` จาก `RETENTIONOPS_ROOT` ไปทั้งสองคำสั่ง CLI ตรวจผลใน
root ชั่วคราวและเทียบ hash ของฐานข้อมูลใน repo ก่อนและหลัง ดูขั้นตอนและผลที่วัดได้ใน
`docs/evidence/LOCAL_REPLAY_REVIEW_2026-11-22.md`

## 2026-12-13 — ตรวจคะแนนก่อนเปิดใช้งาน และผูกคำแนะนำ AI กับข้อมูลบนหน้า

ใช้เกณฑ์เดียวกันก่อนเปลี่ยน active release และเมื่อเปิดอ่านคะแนน ตรวจ source, cutoff,
วันพร้อมใช้ของ label และจำนวนผู้เลิกใช้บริการเทียบกับผลประเมินที่บันทึกไว้ ไฟล์ของรุ่นที่
ตรวจไม่ผ่านจะไม่ทำให้ SQLite เปลี่ยนไปใช้คะแนนชุดนั้น ส่วน System ยังแสดงประวัติการรัน
แม้จะต้องซ่อนตัวเลขของชุดที่เสีย รุ่นใหม่บันทึกยอดราย cutoff รุ่นเดิมที่ข้อมูลประกอบครบ
ยังอ่านได้ด้วยยอดตาม partition ที่มีอยู่

System และ Overview แสดงจำนวนที่จับได้กับตัวหารของ Recall และ Precision ที่ 10%
หน้าจอเก่าซ่อนคำแนะนำ AI เมื่อ model, source หรือ cutoff ของคำตอบต่างจากข้อมูลที่เปิดอยู่
กด Refresh dashboard เพื่อโหลดชุดปัจจุบันก่อนขอผลใหม่ รายละเอียดการทดสอบอยู่ใน
[หลักฐาน ROP-017](evidence/ROP-017_2026-12-13.md)

## 2026-12-25 — ตรวจค่าที่ใช้จริงก่อนย้อนกลับไปใช้รุ่นเดิม

ลองแก้ค่าบริการ คะแนนท้ายตาราง และ checksum ที่บันทึกไว้ทีละรายการ พบว่า `/ready`
ยังตอบ 200 ทั้งสามครั้ง เพราะจำนวนแถวกับยอดในกลุ่มเสี่ยงสูงยังตรงกัน รุ่นใหม่จึงผูก
ข้อมูลรายแถวและ checksum ของโมเดลเข้ากับรหัสรุ่น ถ้าข้อมูลเปลี่ยน ระบบหยุดแสดงคะแนน
ของรุ่นนั้น แต่ยังอ่านประวัติการรันได้

ใช้ `retentionops releases` ตรวจรุ่นที่มี แล้วระบุทั้งรุ่นเป้าหมายและรุ่นปัจจุบันเมื่อสั่ง
`restore-release` ถ้ามีคนเปลี่ยนรุ่นไปก่อน คำสั่งจะหยุดให้ตรวจใหม่ ทดสอบกรณีที่ฐานข้อมูล
ข้ามการเขียนสถานะสำเร็จด้วย ระบบต้องยกเลิกการเปลี่ยนรุ่นในธุรกรรมเดียวกัน

รอบนี้แยกไลบรารีฝึกโมเดลออกจาก API ใน Docker แล้ว แต่การตรวจแพ็กเกจทั้งโครงการยังพบ
คำเตือน LightGBM ที่ไม่มีรุ่นแก้ไข จึงยังไม่ผ่านเกณฑ์นี้ ดู[ผลการทดสอบและข้อจำกัด](evidence/ROP-018_2026-12-25.md)

## 2026-12-25 — ถ้าสลับรุ่นระหว่างรอ AI คำตอบยังใช้ได้ไหม

ถ้าเปิดหน้ารุ่น A แล้วกดถาม AI ระหว่างรออาจมีคนกู้ระบบกลับไปใช้รุ่น B ได้ ถึงคำตอบจะตรงกับ
หน้า A ทุกอย่าง ก็ไม่ตรงกับรุ่นที่ระบบกำลังให้บริการแล้ว การตรวจเฉพาะในเบราว์เซอร์จึงไม่พอ

เราให้ API อ่านข้อมูลที่ตรวจสอบแล้ว ปิดการเชื่อมต่อ SQLite ก่อนเรียก Ollama แล้วอ่านซ้ำก่อนส่งผล
ลองสลับรุ่นผ่าน CLI ขณะ Qwen3 กำลังทำงานจริง ระบบสลับได้โดยไม่ต้องรอโมเดล และหน้าเว็บ
ขอให้รีเฟรชแทนการแสดงคำตอบเก่า วิธีนี้ตรวจสถานะสองจังหวะ ไม่ได้เฝ้าดูการเปลี่ยนรุ่นตลอดเวลา

เมื่อใช้รุ่นเดิม Qwen3 เลือกให้ดูจำนวนผู้เลิกใช้บริการ ระบบนำตัวเลขจากตารางมาแสดง 104 จาก
650 ราย (16.0%) ส่วนกลุ่มคะแนนสูงสุด 65 รายพบผู้เลิกใช้บริการ 19 ราย ดังนั้น precision คือ
19/65 และ recall คือ 19/104 คนละตัวหารกัน ทั้งหมดเป็นข้อมูลจำลอง ดู[ผลทดสอบและภาพหน้าจอ](evidence/ROP-019_2026-12-25.md)

## 2026-12-25 — ถ้าทีมตรวจเพิ่มได้อีก 65 ราย จะพบอะไรเพิ่ม

จากข้อมูลจำลอง 650 ราย มีผู้ที่ไม่ต่ออายุ 104 ราย ในกลุ่มคะแนนสูงสุด 65 รายพบ 19 ราย
เมื่อขยายเป็น 130 รายพบ 33 ราย เท่ากับตรวจเพิ่ม 65 รายและพบเพิ่ม 14 ราย สัดส่วนที่พบจาก
ผู้ไม่ต่ออายุทั้งหมด (recall) เพิ่มจาก 18.3% เป็น 31.7% แต่สัดส่วนที่พบในกลุ่มที่ตรวจ (precision)
ลดจาก 29.2% เป็น 25.4% กราฟจึงแสดงทั้งสองค่า ตัวเลขนี้บอกผลย้อนหลัง ไม่ได้บอกว่าติดต่อแล้ว
จะรักษาลูกค้าไว้ได้กี่ราย

ถ้าเลือก 130 รายแล้วกรองเฉพาะคนที่ปิดการต่ออายุอัตโนมัติ ระบบต้องคัดจาก 130 รายเดิม
ถ้ากรองก่อนแล้วค่อยเลือก 130 ราย จะดึงคนอันดับถัดไปเข้ามา ทำให้รายชื่อไม่ตรงกับกราฟ
เราจึงใช้ลำดับเดียวกันทั้งสองหน้า ถ้าคะแนนเท่ากันให้เรียงตามรหัสลูกค้า และตรวจรุ่นก่อนเปิดคิว

ตอนลองกดลูกศรขวาสองครั้งติดกัน พบว่าแถบเลื่อนจาก 10% ไปแค่ 15% เพราะหน้าเว็บรอให้ URL
เปลี่ยนก่อนอัปเดตค่า การทดสอบเดิมรอทีละขั้นจึงไม่เจอปัญหา เราเพิ่มเคสที่ไม่รอระหว่างสองครั้ง
และให้แถบเลื่อนตอบสนองทันที ระหว่างซ้อมสลับรุ่น รายละเอียดลูกค้าคนถัดไปยังอ่านจากรุ่นเดิม
แต่เมื่อโหลดคิวเก่าใหม่ API ตอบ 409 พอกู้รุ่นเดิมกลับมา รายชื่อหน้าแรกทั้ง 12 รายเรียงเหมือนเดิม
ดู[ภาพหน้าจอและขั้นตอนทดสอบ](evidence/ROP-020_2026-12-25.md)

## 2026-12-25 — งานล่าสุดสำเร็จ แล้วงานก่อนหน้าจบหรือยัง

เราลองหยุดโปรเซสทดสอบหลังเขียนเวลาเริ่มลง SQLite แล้วสร้างไฟล์เหตุการณ์จำลองอีก 10 ครั้ง
ทุกครั้งสำเร็จ ตารางที่แสดงเฉพาะ 10 รายการล่าสุดจึงไม่มีงานที่ถูกหยุดให้เห็น ทั้งที่ฐานข้อมูลยังเก็บ
สถานะ `running` โดยไม่มีเวลาจบ

ตอนนี้ API นับงานที่ไม่มีบันทึกจบจากประวัติทั้งหมดแยกจากตาราง และแสดงรหัสกับเวลาเริ่มของงาน
ที่เก่าที่สุดให้ตรวจต่อ หลังทดสอบซ้ำยังเห็น 1 งาน แม้ตารางจะแสดงว่าสำเร็จทั้ง 10 ครั้ง รุ่นคะแนนเดิม
ยังให้บริการได้ ข้อมูลสองส่วนนี้ตอบคนละคำถาม: `/ready` ตรวจรุ่นคะแนน ส่วนประวัติงานบอกว่า
มีบันทึกอะไรอยู่ ถ้าจะสั่งรันใหม่ต้องตรวจโปรเซสก่อน เพราะเวลาเริ่มเพียงอย่างเดียวบอกไม่ได้ว่า
โปรเซสยังทำงานอยู่หรือหยุดไปแล้ว ดู[ผลทดสอบ](evidence/ROP-021_2026-12-25.md)

## 2026-12-25 — รวม GCS/BigQuery adapter เข้ากับ release ปัจจุบัน (ROP-022)

นำ adapter ที่ทดสอบด้วย fake clients มารวมกับ branch หลัง ROP-021 ใน worktree แยก มี conflict
ใน CLI, test และเอกสารหลายไฟล์ จึงรวมโดยคง `releases`/`restore-release`, event pipeline,
การรักษา active release เมื่อ local run ล้มเหลว และการนับ unfinished attempts ไว้ คำสั่ง
`publish-gcp` โหลดโค้ด cloud แบบ explicit เท่านั้น; Google SDK อยู่ใน hash lock แยกและไม่เป็น
dependency ของ local runtime

การตรวจ integration พบว่าคิวรี reconciliation กรอง `source_release_id` แต่ยังไม่ระบุ partition
`complete_through` ของตาราง จึงเพิ่ม DATE parameter ให้ตรงกับ source manifest พร้อมคง
`maximum_bytes_billed` และทดสอบ location, parameter และ cap ด้วย fake client นอกจากนี้ error
จาก cloud command แจ้งให้ตรวจ object/job state ก่อน retry เพราะ GCS อาจเขียนสำเร็จก่อน
BigQuery ล้มเหลว; ไม่แสดงข้อความว่าผล cloud ไม่มีบางส่วน

ผลตรวจ local: 271 Pytest ผ่าน, Ruff check/format ผ่าน, CLI smoke กับ root ชั่วคราวผ่าน,
contract generation ไม่ทำให้ไฟล์เปลี่ยน, browser suite 49 ผ่าน, production build/typecheck/lint
ผ่าน และ npm audit ไม่พบช่องโหว่ ส่วน `pip-audit` ของ cloud lock ไม่พบช่องโหว่ แต่ lock หลักยัง
ติด `lightgbm 4.7.0 / CVE-2026-92786` จึงไม่ยกเว้น gate นี้ ทดสอบอีก environment ที่ติดตั้ง
เฉพาะ default lock พบว่า CLI import ได้โดยไม่มี `google` package; 270 tests ผ่านและ test ที่ต้อง
ใช้ SDK ถูก skip 1 รายการตามที่ตั้งใจ

เครื่อง local ไม่มี Docker daemon จึงไม่ได้รัน container เอง แต่ GitHub Actions run `51769636458`
ผ่านทั้ง browser และ container jobs รวม failure-intake/restore checks ส่วน Python job ผ่าน smoke
และ contract แล้วหยุดที่ full `pip-audit` ซึ่งยังพบ `lightgbm 4.7.0 / CVE-2026-92786`; cloud-lock
audit ใน CI จึงยังไม่ถูกรัน (ตรวจแยกในเครื่องแล้วผ่าน) ไม่ได้ใช้ ADC หรือเรียก GCP; tests ใช้
fake clients เท่านั้น จึงไม่ใช่หลักฐาน IAM, region, cost หรือ integration จริง ทดสอบซ้ำจาก clean
worktree ที่ commit `1de0f15` ผ่าน local smoke, contract, cloud-lock audit, frontend build และ
browser 49 tests รายละเอียดอยู่ใน [ROP-022 evidence](evidence/ROP-022_2026-12-25.md)

## 2026-12-26 — ไฟล์พร้อมแล้ว แต่ประวัติงานยังขึ้นว่ากำลังทำ (ROP-023)

เราจำลองให้ SQLite ข้ามการบันทึกผลสำเร็จโดยไม่แจ้งข้อผิดพลาด ทั้ง `generate-events` และ
`ingest-events` เคยคืนรหัส `0` ทั้งที่ประวัติยังเป็น `running` เพราะคำสั่ง SQL ทำงานจบได้แม้จะ
ไม่ได้แก้ไขสักแถว ตอนนี้ระบบตรวจว่าบันทึกจุดเริ่มและจุดจบได้ครั้งละหนึ่งแถว ถ้าบันทึกจุดเริ่มไม่ได้
จะไม่สร้างไฟล์ ถ้าไฟล์เสร็จแล้วแต่บันทึกผลไม่ได้ คำสั่งจะคืนรหัส `1` และเก็บไฟล์ไว้ให้ตรวจสอบ

เราทดสอบซ้ำกับข้อมูลจำลอง 5,877 รายการ หลังแก้สาเหตุแล้วรันคำสั่งเดิม ระบบใช้ไฟล์เดิมและ
บันทึกความพยายามครั้งใหม่แยกจากครั้งที่ล้มเหลว เมื่อตรวจผ่าน API คะแนนและลำดับของลูกค้า
กลุ่มเสี่ยงสูงสุด 20% ทั้ง 130 รายยังเหมือนเดิม ถ้ายังเห็นงานที่ไม่มีเวลาจบ ให้ตรวจว่าโปรเซสหยุดแล้ว
ก่อนลองอีกครั้ง ดู[ผลทดสอบและข้อจำกัด](evidence/ROP-023_2026-12-26.md)

## 2026-12-26 — อันดับเหมือนเดิม แต่คะแนนอาจผิดได้ (ROP-024)

เราลดความน่าจะเป็นของลูกค้าทุกคนลงครึ่งหนึ่งในฐานทดสอบรุ่นเก่า ลำดับลูกค้าและจำนวนคนที่พบในกลุ่มเสี่ยงสูงยังเท่าเดิม แต่ค่า Brier ที่วัดความคลาดเคลื่อนของคะแนนเปลี่ยนไป ตอนนี้ระบบคำนวณค่านี้ซ้ำจากคะแนนที่ให้บริการและผลลัพธ์จริงในข้อมูลจำลอง หากไม่ตรงกับรายงานจะหยุดให้บริการคะแนนรุ่นนั้น

ก่อนฝึกโมเดล ระบบตรวจแยกแต่ละเดือนและจัดลำดับข้อมูลให้แน่นอน ส่วนขั้นนำเข้า CSV ใช้สำเนาเดียวตั้งแต่ตรวจจนถึงเผยแพร่ เมื่อทดลองรัน 6 ชุดในโฟลเดอร์แยกกัน แต่ละชุดได้รหัสรุ่นซ้ำตามเดิม ดู[ผลทดสอบและลำดับตรวจ PR](evidence/ROP-024_2026-12-26.md)

## 2026-12-26 — ลิงก์เดียวกัน แต่เปิดได้คนละคิว (ROP-025)

เมื่อใส่ `top_pct=10&top_pct=20` ในลิงก์เดียวกัน หน้าเว็บเคยเลือกค่าแรก ส่วน API ที่รับลิงก์โดยตรงเลือกค่าหลัง ถ้ามีลูกค้า 650 ราย คนหนึ่งอาจตรวจ 65 ราย แต่อีกคนตรวจ 130 ราย ตอนนี้ทั้งสองทางปฏิเสธคำขอที่กำกวม ผู้ใช้ต้องเลือกลำดับและขนาดคิวใหม่

ฝั่งข้อมูลก็มีปัญหาคล้ายกัน ถ้าแถว JSONL มี `customer_id` สองครั้ง ตัวอ่านเคยเก็บแค่ค่าหลัง ตอนนี้ระบบหยุดนำเข้าและบอกเลขบรรทัด นอกจากนี้ยังตรวจชนิดข้อมูลใน manifest เพราะ Python ถือว่า `true` ใน JSON เท่ากับเลข `1` เมื่อแปลงมาเปรียบเทียบแบบปกติ ดู[หลักฐานการตรวจ contract](evidence/ROP-025_2026-12-26.md)

## 2026-12-26 — ตรวจผลก่อนยืนยันการเปลี่ยนรุ่น (ROP-026)

ในการทดสอบ SQLite รายงานว่าแก้ไขสำเร็จหนึ่งแถว แต่คำสั่งที่ทำงานต่อจากนั้นเปลี่ยนจำนวนผลลัพธ์เป็นศูนย์ ตอนนี้ระบบอ่านประวัติงานและตัวชี้รุ่นซ้ำก่อนยืนยัน ถ้าข้อมูลไม่ตรงกัน ระบบจะย้อนรายการในฐานข้อมูลและยังให้บริการคะแนนรุ่นเดิม ดู[ผลทดสอบการกู้คืนระหว่างอ่านข้อมูล](evidence/ROP-026_2026-12-26.md)

## 2026-12-26 — อ่านประวัติทีละคนโดยไม่ทิ้งรายการแก้ไข (ROP-027)

เดิมระบบเก็บเหตุการณ์ของลูกค้าทุกคนไว้พร้อมกัน เมื่อเปลี่ยนมาอ่านทีละคน ข้อมูลจำลอง 5,000 รายที่มี 535,895 เหตุการณ์ใช้หน่วยความจำสูงสุดลดจาก 1,378 เหลือ 322 MiB และเวลารันลดจาก 10.83 เหลือ 6.39 วินาที ตัวเลขนี้เป็นค่ามัธยฐานจากการรันสามรอบต่อรุ่นบน Mac เครื่องเดียวกัน คะแนนและลำดับลูกค้าตรงกันทั้ง 5,000 ราย

ถ้าข้อมูลของคนแรกมีรายการแก้ไขอยู่ท้ายไฟล์ เราจะสรุปผลจากช่วงแรกทันทีไม่ได้ ระบบจึงเริ่มอ่านใหม่ เก็บตำแหน่งของแต่ละแถวในไฟล์ชั่วคราว แล้วคำนวณจากประวัติที่ครบ วิธีนี้ใช้ดิสก์เพิ่มและช้าลงเมื่อข้อมูลเรียงสลับกัน ส่วนการเปิดคิวพร้อมกันสี่คนยังช้ากว่าการอ่านทีละคำขอ ดู[วิธีวัดและผลทดสอบ](evidence/ROP-027_2026-12-26.md)

## 2026-12-26 — รอก่อนเปิดฐานข้อมูล และตรวจแพ็กเกจที่ติดตั้งจริง (ROP-028)

เมื่อเปิดคิวพร้อมกัน 8 คน แต่ละคำขอต้องตรวจข้อมูลลูกค้า 5,000 รายทั้งชุด แม้หน้าที่เปิดจะแสดงแค่ 100 ราย การตรวจพร้อมกันทำให้ช้าลงมาก จึงเปลี่ยนให้รอก่อนเปิดฐานข้อมูล พอถึงคิวจึงอ่านและตรวจข้อมูลใหม่ เวลาตอบกลับที่เปอร์เซ็นไทล์ 95 ลดจาก 4.80 เหลือ 0.63 วินาทีในการทดสอบ 104 คำขอต่อรุ่น ถ้ามีการกู้คืนระหว่างรอ ลิงก์คิวรุ่นเก่าจะได้ 409 แทนการแสดงอันดับของอีกรุ่น

ตอนแยกชุดติดตั้ง API การตรวจไฟล์ lock รอบแรกผ่าน แต่พอตรวจสิ่งที่ติดตั้งจริงกลับพบ `pip` และ `setuptools` รุ่นเก่าที่ Python ใส่มาให้ตอนสร้างสภาพแวดล้อม จึงระบุรุ่นและแฮชของทั้งสองตัว และให้ CI ตรวจซ้ำหลังติดตั้ง ตอนนี้ API อ่านคะแนนจากทั้งสองโมเดลได้โดยไม่ต้องติดตั้ง LightGBM ส่วนชุดฝึกยังติด [#27](https://github.com/Palapluem/RetentionOps/issues/27) ดู[หลักฐานการทดสอบ](evidence/ROP-028_2026-12-26.md)

## 2026-12-26 — แยกคิวเต็มออกจากข้อมูลเสีย และตรวจรายการแพ็กเกจให้ครบ (ROP-029)

ถ้าคำขอเข้ามาเกิน 16 รายการรวมงานที่กำลังตรวจ หรือรอเริ่มตรวจเกิน 3 วินาที API จะตอบ 503 พร้อม `Retry-After: 1` งานที่หมดเวลาจะไม่กลับมาเปิดฐานข้อมูลทีหลัง ส่วน 503 ที่ไม่มีคำแนะนำให้รออาจเกิดจากข้อมูลไม่ครบหรือบริการขัดข้อง ต้องตรวจสถานะก่อนลองใหม่ โดยเฉพาะการขอคำแนะนำจากโมเดล เพราะโมเดลอาจประมวลผลไปแล้วแต่ยังตรวจผลซ้ำไม่ได้

ลองติดตั้ง `packaging` เพิ่มในชุด API ชั่วคราว แม้ `pip check` กับ `pip-audit` จะผ่าน แต่รายการที่ติดตั้งจริงเกินจากที่กำหนดไว้หนึ่งตัว จึงเพิ่มการเทียบชื่อและรุ่นกับ lock ใน CI ด้วย พอรันบน Linux ระบบพบทั้ง `packaging` และ `wheel` ติดมากับอิมเมจตั้งต้น จึงเอาออกเฉพาะตอนสร้างอิมเมจ API และคงไว้ในชุดฝึก การตรวจนี้ยังไม่ปิดปัญหา LightGBM ในชุดฝึก ดู[ผลตรวจและข้อจำกัด](evidence/ROP-029_2026-12-26.md)

## 2026-12-26 — ถ้าเลิกใช้ LightGBM ใครจะหลุดจากคิวตรวจ (ROP-030)

ลองใช้ `HistGradientBoostingClassifier` ที่มีอยู่ใน scikit-learn แทน LightGBM โดยยังให้ Logistic Regression แข่งด้วยเกณฑ์เดิม ในการเทียบข้อมูลจำลอง 28 คู่ คะแนน AP บนชุดทดสอบเฉลี่ยขยับจาก 0.3179 เป็น 0.3199 แต่มี 20 คู่ที่ทั้งสองระบบเลือก Logistic Regression เหมือนกัน ค่าเฉลี่ยจึงไม่ได้บอกว่าต้นไม้รุ่นใหม่ดีกว่ารุ่นเดิม

ตัวอย่างที่ควรดูคือ snapshot 650 ราย seed 100 แม้โมเดลใหม่ชนะในชุด validation แต่พอดู 65 อันดับแรกของชุดทดสอบ กลับพบคนที่เลิกใช้บริการเพียง 20 ราย เทียบกับ 26 รายเดิม เราจึงรายงานข้อเสียนี้ไว้ให้เจ้าของพิจารณา ไม่ใช้ผลชุดทดสอบกลับไปแก้เกณฑ์เลือกโมเดล ดู[การทดลองและผลกู้คืนรุ่นก่อน](evidence/ROP-030_2026-12-26.md)

ฝั่ง AI การส่งข้อมูลไป `127.0.0.1` บอกแค่ว่าโปรแกรมแรกที่รับข้อมูลอยู่ในเครื่อง ไม่ได้ยืนยันว่าโปรแกรมนั้นจะประมวลผลเอง จึงตรวจว่า Ollama ปิด Cloud ก่อนทุกครั้ง ระบุ `:local` ในคำขอ และไม่ส่งข้อมูลสรุปหากยืนยันไม่ได้ ดู[ผลตรวจขอบเขตสิทธิ์และข้อจำกัด](evidence/ROP-030_AGENT_SECURITY_2026-12-26.md)

## 2026-12-26 — ผสมสองโมเดลแล้วคิวตรวจดีขึ้นจริงไหม (ROP-031)

กำหนดวิธีทดลองไว้ก่อนดูผล แล้วสร้างข้อมูลใหม่ 124 ชุด ลองเฉลี่ยความน่าจะเป็นจาก Logistic Regression 75% กับต้นไม้แบบ histogram 25% และเลือกใช้ผลผสมเฉพาะเมื่อคะแนน AP เดือนสิงหาคมดีกว่า Logistic Regression เดี่ยว จากนั้นค่อยเปิดดูผลเดือนกันยายน

ในกลุ่มหลักที่จำลองจากเหตุการณ์ 650 รายต่อชุด 50 ชุด วิธีนี้พบผู้เลิกใช้บริการ 1,110 รายใน 3,250 ตำแหน่ง เทียบกับ 1,092 รายของ ROP-030 และ 1,099 รายของ Logistic Regression เดี่ยว แต่ช่วงประมาณค่าผลต่าง AP เทียบกับโมเดลเดี่ยวยังคร่อมศูนย์ จึงยังไม่เปลี่ยนวิธีฝึก ไม่ปรับน้ำหนักซ้ำจากผลเดือนกันยายน และไม่เพิ่ม LightGBM กลับเข้าโครงการ

ตัวอย่าง seed 31001 อธิบายว่าทำไมต้องดูทั้งสองตัวเลข: AP ขยับจาก 0.3632 เป็น 0.3676 แต่ใน 65 อันดับแรกกลับเจอผู้เลิกใช้บริการลดจาก 31 เป็น 26 ราย ดู[ผลรายกลุ่มและเกณฑ์ตัดสิน](evidence/ROP-031_2026-12-26.md)

## 2026-12-26 — ดูกิจกรรมย้อนหลังนานขึ้น ช่วยให้เลือกคนเข้าคิวได้ดีขึ้นไหม (ROP-032)

ลองใช้ Logistic Regression ตัวเดิม แต่เปลี่ยนจากจำนวนวันที่ใช้งานใน 30 วัน เป็นสัดส่วนวันที่ใช้งานในช่วงย้อนหลังไม่เกิน 90 วัน ถ้าเพิ่งเริ่มแผนมา 10 วันและใช้งานวันเดียว ค่าที่ได้คือ 1/10 ไม่ใช่ 1/90

เมื่อให้ตรวจ 65 รายต่อชุด รวม 100 ชุดจำลอง LR90 พบผู้ไม่ต่ออายุ 2,264 ราย เทียบกับ 2,195 รายของ v3 และ 2,228 รายของ LR30 แต่เมื่อเทียบกับ v3 มีคนหลุดจากคิวเดิม 1,307 ราย และมี 30 ชุดที่พบผู้ไม่ต่ออายุน้อยลง ตัวเลขที่เพิ่มสุทธิ 69 รายจึงไม่ได้หมายความว่าทุกทีมจะได้ผลดีขึ้นทุกครั้ง

ตัวสร้างข้อมูลกำหนดโอกาสใช้งานรายวันของแต่ละคนไว้คงที่ การดูนานขึ้นจึงช่วยประมาณค่านั้นได้แม่นขึ้น แต่อาจกลบสัญญาณของคนที่เพิ่งหยุดใช้งานได้ การผสมโมเดลยังไม่เห็นประโยชน์ที่สม่ำเสมอ จึงเสนอให้ทบทวน LR90 แยกต่างหาก โดยยังไม่เปลี่ยนระบบที่ให้คะแนน ดู[ผลทดลองและข้อจำกัด](evidence/ROP-032_2026-12-26.md)

## 2026-12-26 — ไม่มีประวัติการใช้งาน เพราะคนหยุดใช้หรือระบบหยุดส่งข้อมูล (ROP-033)

ลองซ่อนกิจกรรม 30 วันล่าสุดของลูกค้าจำลองกลุ่มเดิม แล้วเปลี่ยนเฉพาะผลต่ออายุในอนาคต โมเดลเห็นข้อมูลเหมือนกันจึงต้องให้คะแนนเท่ากันทั้งสองครั้ง LR90 ประเมินความเสี่ยงเฉลี่ยของกลุ่มนี้ไว้ที่ 20.78% แต่สัดส่วนที่ไม่ต่ออายุในสถานการณ์จำลองหนึ่งอยู่ที่ 14.81% อีกสถานการณ์อยู่ที่ 44.67%

เมื่อข้อมูลหายอย่างเดียว คิว Top 10% ของ LR90 พบผู้ไม่ต่ออายุมากกว่า v3 รวม 239 ราย แต่เมื่อจำลองว่าหยุดใช้งานและไม่ต่ออายุเพิ่ม คิวเดิมพบน้อยกว่า v3 ถึง 108 ราย จึงยังไม่เปลี่ยนโมเดล แม้ผลชุดปกติจะดีขึ้นซ้ำอีกครั้ง สิ่งที่ควรตรวจต่อคือมีหลักฐานจากระบบต้นทางว่าส่งข้อมูลครบหรือไม่ เพราะการไม่มีแถวกิจกรรมอย่างเดียวตอบไม่ได้ ดู[ผลและวิธีทดสอบ](evidence/ROP-033_2026-12-26.md)

## 2026-12-27 — ก่อนตีความว่าลูกค้าหยุดใช้ ต้องรู้ว่าเราได้รับข้อมูลอะไรบ้าง (ROP-034)

เราลองลบข้อมูลกิจกรรม 2,178 แถวระหว่างส่งไฟล์ โดยยังระบุวันสิ้นสุดข้อมูลเดิม ระบบรับไฟล์ได้เพราะรูปแบบถูกต้อง แต่พอเทียบวันใช้งานกับหลักฐานที่สร้างไว้ก่อนส่ง ระบบหยุดก่อนฝึกโมเดลและคิวเดิมยังตรงครบ 65 ราย แม้ย้ายวันใช้งานโดยไม่เปลี่ยนจำนวนวันก็ตรวจพบ ข้อจำกัดคือถ้าต้นทางไม่เคยบันทึกกิจกรรมนั้น หลักฐานนี้ก็ไม่รู้ว่ามีอะไรหายไป

ทดลองดูทั้ง 7, 30 และ 90 วันกับข้อมูลจำลองใหม่ 20 ชุด เมื่อข้อมูลหายอย่างเดียว คิว 10% แรกพบผู้ไม่ต่ออายุเพิ่ม 99 รายเทียบกับ v3 แต่เมื่อจำลองว่าลูกค้าหยุดใช้จริง คิวเดิมกลับพบน้อยกว่า 40 ราย จึงเก็บฟีเจอร์ใหม่ไว้สำหรับวิเคราะห์ ยังไม่เปลี่ยนโมเดลที่ใช้จัดอันดับ

SHAP ช่วยอธิบายว่าฟีเจอร์แต่ละตัวทำให้คะแนนต่างจากค่าอ้างอิงเท่าไร แต่ไม่ได้บอกว่าถ้าเราเปลี่ยนฟีเจอร์นั้นแล้วลูกค้าจะอยู่ต่อ ตัวจำลองจึงให้ผู้ใช้กำหนดสมมติฐานเอง เช่น ถ้าติดต่อ 65 รายแต่ไม่มีใครอยู่ต่อเพราะแคมเปญ ผลสุทธิจะติดลบ 285 หน่วยตามต้นทุนที่ตั้งไว้ แม้โมเดลจัดอันดับได้ดี

อีกจุดที่พบตอนทดสอบคือคำสั่งบันทึกว่างานสำเร็จอาจทำให้ข้อมูลที่เพิ่งตรวจหายไปผ่าน trigger ตอนนี้ทั้งการเผยแพร่และกู้คืนจะยกเลิกธุรกรรมหากมีการเขียนเกินกว่าที่อนุญาต ดู[ผลทดสอบและภาพหน้าจอ](evidence/ROP-034_2026-12-27.md) และ[ลำดับตรวจ PR](wayfinder/map.md)

เพิ่ม `check-activity` สำหรับตรวจไฟล์หลังรับเข้าโดยไม่ต้องฝึกโมเดล ลองลบกิจกรรมแค่หนึ่งแถวก็ตรวจพบ โดยประวัติงานและคะแนนเดิมไม่เปลี่ยน จำนวน 2,600 ที่รายงานคือ 650 ราย × 4 วันตัดข้อมูล ไม่ใช่ลูกค้า 2,600 ราย ตอนฝึกจริงต้องส่งหลักฐานให้ `run-events` ตรวจซ้ำ เพราะไฟล์อาจเปลี่ยนหลังตรวจครั้งแรก
