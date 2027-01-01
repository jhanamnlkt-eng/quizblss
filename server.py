import json
import os
import re
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib import request, error

HOST = "0.0.0.0"
PORT = int(os.environ.get("PORT", "8000"))
MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite")

class QuizMateHandler(SimpleHTTPRequestHandler):
    def do_POST(self):
        if self.path.rstrip("/") != "/api/generate-quiz":
            return self.send_json(404, {"error": "Unknown API endpoint."})

        api_key = os.environ.get("GEMINI_API_KEY", "").strip()
        if not api_key:
            return self.send_json(503, {"error": "The AI service is not configured yet. Please try again later."})

        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > 2_000_000:
                return self.send_json(400, {"error": "Request is empty or too large (maximum 2 MB)."})
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            lesson = str(payload.get("lesson", "")).strip()
            count = max(1, min(int(payload.get("count", 10)), 100))
            qtype = str(payload.get("type", "mixed")).lower()
            if not lesson:
                return self.send_json(400, {"error": "No lesson text was received. Please upload a readable lesson file."})

            instructions = {
                "mc": "Use only multiple-choice questions. Each must have exactly four options.",
                "id": "Use only identification questions with concise answers.",
                "tf": "Use only true-or-false questions. Answers must be exactly True or False.",
                "mixed": "Use a balanced mix of multiple-choice, identification, and true-or-false questions."
            }.get(qtype, "Use a balanced mix of multiple-choice, identification, and true-or-false questions.")

            prompt = f'''You are QuizMate, a careful educational quiz writer. Create exactly {count} questions using ONLY the lesson text below. Do not add outside facts. Avoid duplicates and use clear student-friendly wording.
{instructions}
Return ONLY valid JSON in this shape:
{{"questions":[{{"type":"mc","text":"...","options":["A","B","C","D"],"answer":"exactly one option"}},{{"type":"id","text":"...","answer":"...","alt":"optional"}},{{"type":"tf","text":"...","answer":"True"}}]}}
For mc, answer must exactly match one option. For tf, answer must be exactly True or False. Types must be mc, id, or tf.
LESSON:
{lesson[:80000]}'''

            body = {
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {"temperature": 0.3, "responseMimeType": "application/json"}
            }
            req = request.Request(
                f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL}:generateContent",
                data=json.dumps(body).encode("utf-8"),
                headers={"Content-Type": "application/json", "x-goog-api-key": api_key},
                method="POST"
            )
            try:
                with request.urlopen(req, timeout=120) as response:
                    result = json.loads(response.read().decode("utf-8"))
            except error.HTTPError as exc:
                detail = exc.read().decode("utf-8", "replace")[:1000]
                print(f"Gemini API error {exc.code}: {detail}", flush=True)
                return self.send_json(502, {"error": f"The AI service returned an error ({exc.code}). Please try again later."})
            except Exception as exc:
                print(f"Gemini connection error: {exc}", flush=True)
                return self.send_json(502, {"error": "Could not connect to the AI service. Please try again later."})

            candidates = result.get("candidates", [])
            parts = candidates[0].get("content", {}).get("parts", []) if candidates else []
            raw = "\n".join(p.get("text", "") for p in parts if isinstance(p, dict))
            raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw.strip(), flags=re.I)
            data = json.loads(raw)
            cleaned = []
            for q in data.get("questions", []):
                if not isinstance(q, dict) or not q.get("text") or not q.get("answer"):
                    continue
                typ = q.get("type")
                if typ not in ("mc", "id", "tf"):
                    continue
                item = {"type": typ, "text": str(q["text"]), "answer": str(q["answer"])}
                if typ == "mc":
                    options = q.get("options")
                    if not isinstance(options, list) or len(options) < 2:
                        continue
                    item["options"] = [str(v) for v in options[:4]]
                    while len(item["options"]) < 4:
                        item["options"].append("")
                    if item["answer"] not in item["options"]:
                        continue
                if typ == "id" and q.get("alt"):
                    item["alt"] = str(q["alt"])
                cleaned.append(item)
            if not cleaned:
                return self.send_json(502, {"error": "The AI did not return valid questions. Try another lesson file."})
            return self.send_json(200, {"questions": cleaned[:count]})

        except (ValueError, json.JSONDecodeError) as exc:
            return self.send_json(400, {"error": f"Invalid request: {exc}"})
        except Exception as exc:
            print(f"Server error: {exc}", flush=True)
            return self.send_json(500, {"error": "Something went wrong on the server. Please try again."})

    def send_json(self, status, obj):
        data = json.dumps(obj).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, fmt, *args):
        print("%s - %s" % (self.address_string(), fmt % args), flush=True)

if __name__ == "__main__":
    os.chdir(Path(__file__).resolve().parent)
    print(f"QuizMate server listening on port {PORT}", flush=True)
    print(f"Gemini model: {MODEL}", flush=True)
    ThreadingHTTPServer((HOST, PORT), QuizMateHandler).serve_forever()

