import boto3
REGION = "us-west-2"
ddb = boto3.resource("dynamodb", region_name=REGION)
ssm = boto3.client("ssm", region_name=REGION)
textract = boto3.client("textract", region_name=REGION)
translate = boto3.client("translate", region_name=REGION)
def _p(n): return ssm.get_parameter(Name=n)["Parameter"]["Value"]
SERVICES = _p("/app/workshop/govease/services-table")
APPS = _p("/app/workshop/govease/applications-table")
DOCS_BUCKET = _p("/app/workshop/govease/documents-bucket")
def handler(event, context):
    # The Gateway passes "<target>___<tool>" in the client context; strip the target prefix.
    raw = context.client_context.custom["bedrockAgentCoreToolName"]
    tool = raw.split("___")[-1] if "___" in raw else raw.split("__")[-1]
    return TOOLS[tool](**event)
def _text(block, blocks):
    words = []
    for rel in block.get("Relationships", []):
        if rel["Type"] == "CHILD":
            words += [blocks[c]["Text"] for c in rel["Ids"] if blocks[c]["BlockType"] == "WORD"]
    return " ".join(words)
def _value_text(key_block, blocks):
    for rel in key_block.get("Relationships", []):
        if rel["Type"] == "VALUE":
            return _text(blocks[rel["Ids"][0]], blocks)
    return ""
def extract_document(document_key):
    r = textract.analyze_document(Document={"S3Object": {"Bucket": DOCS_BUCKET, "Name": document_key}}, FeatureTypes=["FORMS"])
    blocks = {b["Id"]: b for b in r.get("Blocks", [])}
    fields = {}
    for b in r.get("Blocks", []):
        if b["BlockType"] == "KEY_VALUE_SET" and "KEY" in b.get("EntityTypes", []):
            key = _text(b, blocks)
            if key:
                fields[key] = _value_text(b, blocks)
    return {"document_key": document_key, "fields": fields}
def _services():
    return ddb.Table(SERVICES).scan().get("Items", [])
def lookup_service(service_type):
    q = str(service_type).strip().lower()
    rows = _services()
    for r in rows:
        name = r.get("name", "").lower()
        if q == r["service_id"].lower() or (q and (q in name or name in q)):
            return r
    return {"error": "not found", "available_services": [{"service_id": r["service_id"], "name": r.get("name")} for r in rows]}
def submit_application(service_type, form_data, citizen_id):
    svc = lookup_service(service_type)
    sid = svc.get("service_id", service_type)
    aid = f"APP-{citizen_id}-{sid}"
    ddb.Table(APPS).put_item(Item={"application_id": aid, "citizen_id": citizen_id, "service_id": sid, "status": "SUBMITTED"})
    return {"application_id": aid, "service_id": sid, "timeline_days": svc.get("timeline_days")}
def check_status(application_id):
    return ddb.Table(APPS).get_item(Key={"application_id": application_id}).get("Item", {"error": "not found"})
def book_appointment(service_type, preferred_date):
    return {"confirmed": True, "service_type": service_type, "date": preferred_date}
def translate_text(text, target_language):
    r = translate.translate_text(Text=text, SourceLanguageCode="auto", TargetLanguageCode=target_language)
    return {"translated_text": r["TranslatedText"], "source_language": r["SourceLanguageCode"], "target_language": r["TargetLanguageCode"]}
TOOLS = {"extract_document": extract_document, "lookup_service": lookup_service,
         "submit_application": submit_application, "check_status": check_status,
         "book_appointment": book_appointment, "translate_text": translate_text}
