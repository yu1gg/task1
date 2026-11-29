"""Bounded, process-local cache for matching explanations."""
from collections import OrderedDict
from hashlib import sha256
import json
from threading import Lock
from time import monotonic

from fastapi import HTTPException


class ExplanationCache:
    def __init__(self, capacity=1024, ttl=3600):
        self.capacity = capacity
        self.ttl = ttl
        self.entries = OrderedDict()
        self.lock = Lock()
        self.in_flight = set()

    def get_or_create(self, key, create):
        with self.lock:
            entry = self.entries.pop(key, None)
            if entry and entry[0] > monotonic():
                self.entries[key] = entry
                return entry[1]
            if key in self.in_flight:
                raise HTTPException(409, "该匹配解释正在生成，请稍后再试。", headers={"Retry-After": "2"})
            self.in_flight.add(key)
        try:
            result = create()
            with self.lock:
                self.entries[key] = (monotonic() + self.ttl, result)
                if len(self.entries) > self.capacity:
                    self.entries.popitem(last=False)
            return result
        finally:
            with self.lock:
                self.in_flight.remove(key)


def explanation_key(teacher_id, job, student, student_skills):
    snapshot = (job.created_at.isoformat(), job.title, job.description, job.requirements,
                [(skill.name, skill.required_level, skill.importance) for skill in job.skills],
                student.created_at.isoformat(),
                [(item.get("name", ""), item.get("level", 0)) for item in student_skills if isinstance(item, dict)])
    fingerprint = sha256(json.dumps(snapshot, ensure_ascii=True, sort_keys=True).encode("ascii")).hexdigest()
    return teacher_id, job.id, student.id, fingerprint
