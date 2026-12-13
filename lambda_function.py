import boto3, html, json, os, re, urllib.request, uuid
from datetime import date

table = boto3.resource("dynamodb").Table("JobApps")
ai = boto3.client("bedrock-runtime")
STAGES = ["Just checking", "Applied", "Interview", "Offer", "Rejected"]

def reply(code, body):
    return {"statusCode": code, "headers": {"Content-Type": "application/json"},
            "body": json.dumps(body, default=int)}

def read_link(url):
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        page = urllib.request.urlopen(req, timeout=8).read(2000000).decode("utf-8", "ignore")
    except Exception:
        raise ValueError("Could not open that link. Paste the description text instead.")
    data = " ".join(re.findall(r"(?is)<script[^>]*ld\+json[^>]*>(.*?)</script>", page))
    body = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>|<[^>]+>", " ", page)
    text = " ".join(html.unescape(re.sub(r"<[^>]+>", " ", data + " " + body)).split())
    if len(text) < 500:
        raise ValueError("That page had too little readable text. Paste the description instead.")
    return text[:12000]

def analyze(jd, resume):
    prompt = ('Compare the resume with the job description. Return only JSON. Use an empty string for company or role if the job text does not show it: '
              '{"company": "hiring company", "role": "job title", "summary": "2 sentences about the job", "score": 0-100, "reason": "2 sentences on why the resume is or is not a good match", "gaps": "short list as one string"}\n'
              f"JOB:\n{jd[:12000]}\nRESUME:\n{resume[:6000]}")
    r = ai.converse(modelId=os.environ["MODEL_ID"],
                    messages=[{"role": "user", "content": [{"text": prompt}]}],
                    inferenceConfig={"maxTokens": 800})
    text = r["output"]["message"]["content"][0]["text"]
    d = json.loads(re.search(r"\{.*\}", text, re.S).group())
    return {"company": str(d.get("company", "")), "role": str(d.get("role", "")), "summary": str(d["summary"]), "score": int(d["score"]), "gaps": str(d["gaps"]),
            "reason": str(d["reason"])}

def lambda_handler(event, context):
    if event.get("headers", {}).get("x-app-key") != os.environ["APP_KEY"]:
        return reply(401, {"error": "wrong passcode"})
    try:
        method = event["requestContext"]["http"]["method"]
        if method == "GET":
            return reply(200, table.scan()["Items"])
        b = json.loads(event["body"])
        if method == "PUT":
            if b["status"] not in STAGES:
                return reply(400, {"error": "unknown status"})
            table.update_item(Key={"id": b["id"]}, UpdateExpression="SET #s = :s",
                              ConditionExpression="attribute_exists(id)",
                              ExpressionAttributeNames={"#s": "status"},
                              ExpressionAttributeValues={":s": b["status"]})
            return reply(200, {"ok": True})
        jd, resume = str(b.get("jd", "")).strip(), str(b.get("resume", "")).strip()
        if not jd or not resume:
            return reply(400, {"error": "add a job link or description, and your resume"})
        link = jd if re.fullmatch(r"https://\S+", jd) else ""
        result = analyze(read_link(link) if link else jd, resume)
        for k in ("company", "role"):
            result[k] = str(b.get(k, "")).strip() or result[k] or "Unknown " + k
        item = {"id": str(uuid.uuid4()), "link": link,
                "status": b["status"] if b.get("status") in STAGES else STAGES[0], "date": date.today().isoformat(),
                **result}
        table.put_item(Item=item)
        return reply(200, item)
    except Exception as err:
        print(repr(err))
        return reply(500, {"error": str(err)})
