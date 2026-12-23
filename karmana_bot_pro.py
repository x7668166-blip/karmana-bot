import asyncio
import base64
import datetime
import html
import io
import json
import os
import sqlite3
import subprocess
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse


def ensure_packages():
    """Kerakli tashqi kutubxonalar mavjudligini tekshiradi va o'rnatadi."""
    required = {
        "aiogram": "aiogram>=3.4.0",
        "openpyxl": "openpyxl>=3.1.0",
        "PIL": "Pillow>=10.0.0",
        "qrcode": "qrcode[pil]>=7.4.0",

    }
    for mod, pkg in required.items():
        try:
            __import__(mod)
        except ImportError:
            subprocess.check_call([sys.executable, "-m", "pip", "install", "-q", pkg])


ensure_packages()

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
import qrcode
from PIL import Image, ImageDraw, ImageFont
from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (
    BufferedInputFile,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
    WebAppInfo,
)

DEFAULT_ADMIN_ID = 1870109200


BASE_DIR = os.path.dirname(os.path.abspath(__file__))
TEACHER_HTML_PATH = os.path.join(BASE_DIR, "teacher_platform.html")
DIRECTOR_HTML_PATH = os.path.join(BASE_DIR, "director_platform.html")
ATTESTATION_DATA_PATH = os.path.join(BASE_DIR, "attestation_data.json")

EMBEDDED_ATTESTATION_DATA = json.loads(r"""{
  "title": "Karmana tumani 2026-yil bahorgi pedagoglar attestatsiyasi natijalari",
  "order_ref": "O'zbekiston Respublikasi Maktabgacha va maktab ta'limi vazirligining 2026-yil 16-iyundagi 213-son buyrug'iga 11-ILOVA",
  "totals": {
    "participants": 755,
    "mandatory": 85,
    "extraordinary": 670,
    "extra_failed": 350,
    "oliy": 79,
    "birinchi": 129,
    "ikkinchi": 149,
    "mutaxassis": 34,
    "not_fit": 11,
    "no_degree_not_fit": 5,
    "excused_absent": 18
  },
  "schools": [
    {
      "num": 1,
      "school": "1-maktab",
      "raw_name": "1-мактаб",
      "participants": 22,
      "mandatory": 4,
      "extraordinary": 18,
      "extra_failed": 12,
      "oliy": 1,
      "birinchi": 0,
      "ikkinchi": 6,
      "mutaxassis": 3,
      "not_fit": 0,
      "no_degree_not_fit": 0,
      "excused_absent": 0
    },
    {
      "num": 2,
      "school": "2-AFCHO'IM",
      "raw_name": "2-АФЧЎИМ",
      "participants": 47,
      "mandatory": 4,
      "extraordinary": 43,
      "extra_failed": 23,
      "oliy": 6,
      "birinchi": 6,
      "ikkinchi": 11,
      "mutaxassis": 0,
      "not_fit": 1,
      "no_degree_not_fit": 0,
      "excused_absent": 3
    },
    {
      "num": 3,
      "school": "3-maktab",
      "raw_name": "3-мактаб",
      "participants": 33,
      "mandatory": 1,
      "extraordinary": 32,
      "extra_failed": 17,
      "oliy": 2,
      "birinchi": 3,
      "ikkinchi": 7,
      "mutaxassis": 0,
      "not_fit": 0,
      "no_degree_not_fit": 0,
      "excused_absent": 1
    },
    {
      "num": 4,
      "school": "4-maktab",
      "raw_name": "4-мактаб",
      "participants": 30,
      "mandatory": 5,
      "extraordinary": 25,
      "extra_failed": 12,
      "oliy": 9,
      "birinchi": 3,
      "ikkinchi": 4,
      "mutaxassis": 0,
      "not_fit": 2,
      "no_degree_not_fit": 0,
      "excused_absent": 2
    },
    {
      "num": 5,
      "school": "5-maktab",
      "raw_name": "5-мактаб",
      "participants": 34,
      "mandatory": 4,
      "extraordinary": 30,
      "extra_failed": 16,
      "oliy": 1,
      "birinchi": 7,
      "ikkinchi": 9,
      "mutaxassis": 1,
      "not_fit": 1,
      "no_degree_not_fit": 0,
      "excused_absent": 1
    },
    {
      "num": 6,
      "school": "6-maktab",
      "raw_name": "6- мактаб",
      "participants": 28,
      "mandatory": 1,
      "extraordinary": 27,
      "extra_failed": 17,
      "oliy": 2,
      "birinchi": 5,
      "ikkinchi": 7,
      "mutaxassis": 1,
      "not_fit": 0,
      "no_degree_not_fit": 0,
      "excused_absent": 0
    },
    {
      "num": 7,
      "school": "7-maktab",
      "raw_name": "7-мактаб",
      "participants": 24,
      "mandatory": 4,
      "extraordinary": 20,
      "extra_failed": 11,
      "oliy": 5,
      "birinchi": 3,
      "ikkinchi": 6,
      "mutaxassis": 0,
      "not_fit": 0,
      "no_degree_not_fit": 0,
      "excused_absent": 2
    },
    {
      "num": 8,
      "school": "8-maktab",
      "raw_name": "8-мактаб",
      "participants": 35,
      "mandatory": 6,
      "extraordinary": 29,
      "extra_failed": 15,
      "oliy": 5,
      "birinchi": 6,
      "ikkinchi": 8,
      "mutaxassis": 0,
      "not_fit": 1,
      "no_degree_not_fit": 0,
      "excused_absent": 1
    },
    {
      "num": 9,
      "school": "9-maktab",
      "raw_name": "9-мактаб",
      "participants": 14,
      "mandatory": 6,
      "extraordinary": 8,
      "extra_failed": 2,
      "oliy": 1,
      "birinchi": 3,
      "ikkinchi": 5,
      "mutaxassis": 3,
      "not_fit": 0,
      "no_degree_not_fit": 0,
      "excused_absent": 1
    },
    {
      "num": 10,
      "school": "10-maktab",
      "raw_name": "10-мактаб",
      "participants": 36,
      "mandatory": 5,
      "extraordinary": 31,
      "extra_failed": 19,
      "oliy": 2,
      "birinchi": 6,
      "ikkinchi": 7,
      "mutaxassis": 1,
      "not_fit": 1,
      "no_degree_not_fit": 0,
      "excused_absent": 0
    },
    {
      "num": 11,
      "school": "11-maktab",
      "raw_name": "11-мактаб",
      "participants": 29,
      "mandatory": 0,
      "extraordinary": 29,
      "extra_failed": 18,
      "oliy": 2,
      "birinchi": 3,
      "ikkinchi": 4,
      "mutaxassis": 2,
      "not_fit": 0,
      "no_degree_not_fit": 0,
      "excused_absent": 0
    },
    {
      "num": 12,
      "school": "12-maktab",
      "raw_name": "12-мактаб",
      "participants": 20,
      "mandatory": 3,
      "extraordinary": 17,
      "extra_failed": 14,
      "oliy": 2,
      "birinchi": 2,
      "ikkinchi": 1,
      "mutaxassis": 1,
      "not_fit": 0,
      "no_degree_not_fit": 0,
      "excused_absent": 0
    },
    {
      "num": 13,
      "school": "13-maktab",
      "raw_name": "13-мактаб",
      "participants": 27,
      "mandatory": 5,
      "extraordinary": 22,
      "extra_failed": 17,
      "oliy": 1,
      "birinchi": 3,
      "ikkinchi": 2,
      "mutaxassis": 2,
      "not_fit": 0,
      "no_degree_not_fit": 2,
      "excused_absent": 0
    },
    {
      "num": 14,
      "school": "14-maktab",
      "raw_name": "14-мактаб",
      "participants": 21,
      "mandatory": 6,
      "extraordinary": 15,
      "extra_failed": 8,
      "oliy": 1,
      "birinchi": 2,
      "ikkinchi": 2,
      "mutaxassis": 2,
      "not_fit": 1,
      "no_degree_not_fit": 3,
      "excused_absent": 0
    },
    {
      "num": 15,
      "school": "15-maktab",
      "raw_name": "15-мактаб",
      "participants": 18,
      "mandatory": 1,
      "extraordinary": 17,
      "extra_failed": 5,
      "oliy": 2,
      "birinchi": 4,
      "ikkinchi": 6,
      "mutaxassis": 1,
      "not_fit": 0,
      "no_degree_not_fit": 0,
      "excused_absent": 0
    },
    {
      "num": 16,
      "school": "16-maktab",
      "raw_name": "16-мактаб",
      "participants": 9,
      "mandatory": 1,
      "extraordinary": 8,
      "extra_failed": 3,
      "oliy": 3,
      "birinchi": 2,
      "ikkinchi": 0,
      "mutaxassis": 1,
      "not_fit": 0,
      "no_degree_not_fit": 0,
      "excused_absent": 0
    },
    {
      "num": 17,
      "school": "17-maktab",
      "raw_name": "17-мактаб",
      "participants": 29,
      "mandatory": 3,
      "extraordinary": 26,
      "extra_failed": 14,
      "oliy": 1,
      "birinchi": 5,
      "ikkinchi": 8,
      "mutaxassis": 1,
      "not_fit": 0,
      "no_degree_not_fit": 0,
      "excused_absent": 0
    },
    {
      "num": 18,
      "school": "18-maktab",
      "raw_name": "18-мактаб",
      "participants": 20,
      "mandatory": 3,
      "extraordinary": 17,
      "extra_failed": 7,
      "oliy": 0,
      "birinchi": 7,
      "ikkinchi": 3,
      "mutaxassis": 3,
      "not_fit": 0,
      "no_degree_not_fit": 0,
      "excused_absent": 0
    },
    {
      "num": 19,
      "school": "19-maktab",
      "raw_name": "19-мактаб",
      "participants": 20,
      "mandatory": 2,
      "extraordinary": 18,
      "extra_failed": 10,
      "oliy": 2,
      "birinchi": 3,
      "ikkinchi": 4,
      "mutaxassis": 0,
      "not_fit": 1,
      "no_degree_not_fit": 0,
      "excused_absent": 1
    },
    {
      "num": 20,
      "school": "20-maktab",
      "raw_name": "20-мактаб",
      "participants": 12,
      "mandatory": 2,
      "extraordinary": 10,
      "extra_failed": 7,
      "oliy": 1,
      "birinchi": 0,
      "ikkinchi": 3,
      "mutaxassis": 0,
      "not_fit": 1,
      "no_degree_not_fit": 0,
      "excused_absent": 0
    },
    {
      "num": 21,
      "school": "21-maktab",
      "raw_name": "21-мактаб",
      "participants": 36,
      "mandatory": 4,
      "extraordinary": 32,
      "extra_failed": 21,
      "oliy": 5,
      "birinchi": 5,
      "ikkinchi": 3,
      "mutaxassis": 2,
      "not_fit": 1,
      "no_degree_not_fit": 0,
      "excused_absent": 1
    },
    {
      "num": 22,
      "school": "22-maktab",
      "raw_name": "22-мактаб",
      "participants": 20,
      "mandatory": 3,
      "extraordinary": 17,
      "extra_failed": 9,
      "oliy": 2,
      "birinchi": 3,
      "ikkinchi": 6,
      "mutaxassis": 0,
      "not_fit": 0,
      "no_degree_not_fit": 0,
      "excused_absent": 1
    },
    {
      "num": 23,
      "school": "23-maktab",
      "raw_name": "23-мактаб",
      "participants": 4,
      "mandatory": 2,
      "extraordinary": 2,
      "extra_failed": 1,
      "oliy": 1,
      "birinchi": 1,
      "ikkinchi": 1,
      "mutaxassis": 1,
      "not_fit": 0,
      "no_degree_not_fit": 0,
      "excused_absent": 0
    },
    {
      "num": 24,
      "school": "24-maktab",
      "raw_name": "24-мактаб",
      "participants": 5,
      "mandatory": 1,
      "extraordinary": 4,
      "extra_failed": 2,
      "oliy": 0,
      "birinchi": 1,
      "ikkinchi": 2,
      "mutaxassis": 0,
      "not_fit": 0,
      "no_degree_not_fit": 0,
      "excused_absent": 0
    },
    {
      "num": 25,
      "school": "25-maktab",
      "raw_name": "25-мактаб",
      "participants": 10,
      "mandatory": 1,
      "extraordinary": 9,
      "extra_failed": 3,
      "oliy": 1,
      "birinchi": 3,
      "ikkinchi": 3,
      "mutaxassis": 0,
      "not_fit": 0,
      "no_degree_not_fit": 0,
      "excused_absent": 0
    },
    {
      "num": 26,
      "school": "26-maktab",
      "raw_name": "26-мактаб",
      "participants": 6,
      "mandatory": 1,
      "extraordinary": 5,
      "extra_failed": 3,
      "oliy": 0,
      "birinchi": 1,
      "ikkinchi": 1,
      "mutaxassis": 1,
      "not_fit": 0,
      "no_degree_not_fit": 0,
      "excused_absent": 0
    },
    {
      "num": 27,
      "school": "27-maktab",
      "raw_name": "27-мактаб",
      "participants": 16,
      "mandatory": 0,
      "extraordinary": 16,
      "extra_failed": 8,
      "oliy": 2,
      "birinchi": 1,
      "ikkinchi": 3,
      "mutaxassis": 2,
      "not_fit": 0,
      "no_degree_not_fit": 0,
      "excused_absent": 1
    },
    {
      "num": 28,
      "school": "28-maktab",
      "raw_name": "28-мактаб",
      "participants": 26,
      "mandatory": 1,
      "extraordinary": 25,
      "extra_failed": 13,
      "oliy": 2,
      "birinchi": 4,
      "ikkinchi": 6,
      "mutaxassis": 1,
      "not_fit": 0,
      "no_degree_not_fit": 0,
      "excused_absent": 1
    },
    {
      "num": 29,
      "school": "29-maktab",
      "raw_name": "29-мактаб",
      "participants": 10,
      "mandatory": 1,
      "extraordinary": 9,
      "extra_failed": 3,
      "oliy": 2,
      "birinchi": 3,
      "ikkinchi": 1,
      "mutaxassis": 1,
      "not_fit": 0,
      "no_degree_not_fit": 0,
      "excused_absent": 0
    },
    {
      "num": 30,
      "school": "30-maktab",
      "raw_name": "30-maktab",
      "participants": 29,
      "mandatory": 1,
      "extraordinary": 28,
      "extra_failed": 11,
      "oliy": 3,
      "birinchi": 8,
      "ikkinchi": 6,
      "mutaxassis": 1,
      "not_fit": 0,
      "no_degree_not_fit": 0,
      "excused_absent": 1
    },
    {
      "num": 31,
      "school": "31-maktab",
      "raw_name": "31-мактаб",
      "participants": 17,
      "mandatory": 2,
      "extraordinary": 15,
      "extra_failed": 8,
      "oliy": 2,
      "birinchi": 4,
      "ikkinchi": 1,
      "mutaxassis": 1,
      "not_fit": 1,
      "no_degree_not_fit": 0,
      "excused_absent": 1
    },
    {
      "num": 32,
      "school": "32-maktab",
      "raw_name": "32-мактаб",
      "participants": 17,
      "mandatory": 0,
      "extraordinary": 17,
      "extra_failed": 4,
      "oliy": 5,
      "birinchi": 3,
      "ikkinchi": 5,
      "mutaxassis": 0,
      "not_fit": 0,
      "no_degree_not_fit": 0,
      "excused_absent": 0
    },
    {
      "num": 33,
      "school": "33-maktab",
      "raw_name": "33- мактаб",
      "participants": 51,
      "mandatory": 2,
      "extraordinary": 49,
      "extra_failed": 17,
      "oliy": 5,
      "birinchi": 19,
      "ikkinchi": 8,
      "mutaxassis": 2,
      "not_fit": 0,
      "no_degree_not_fit": 0,
      "excused_absent": 0
    }
  ],
  "high_scorers": [
    {
      "num": 1,
      "region": "Navoiy viloyati",
      "district": "Karmana tumani",
      "school": "21 - sonli umumta‘lim maktabi",
      "app_id": "A-1284476",
      "full_name": "MOHLAROYIM BAHROMOVA OTABEK QIZI",
      "subject": "Boshlang‘ich ta‘lim",
      "score": 86,
      "category": "Oliy toifa",
      "cert_series": "MMTV-PA-O",
      "cert_number": "0045063",
      "year": 2026,
      "period": "Yanvar-iyun"
    },
    {
      "num": 2,
      "region": "Navoiy viloyati",
      "district": "Karmana tumani",
      "school": "32-sonli umumiy o'rta ta'lim maktabi",
      "app_id": "A-1283012",
      "full_name": "UMIDA G‘AYBULLOYEVA AHMATOVNA",
      "subject": "Ona tili va adabiyot (oʻzbek sinflar uchun)",
      "score": 88,
      "category": "Oliy toifa",
      "cert_series": "MMTV-PA-O",
      "cert_number": "0044911",
      "year": 2026,
      "period": "Yanvar-iyun"
    },
    {
      "num": 3,
      "region": "Navoiy viloyati",
      "district": "Karmana tumani",
      "school": "32 - sonli umumta‘lim maktabi",
      "app_id": "A-1281463",
      "full_name": "IRODA FAXRIYEVA FASLIDDIN QIZI",
      "subject": "Ona tili va adabiyot (oʻzbek sinflar uchun)",
      "score": 96,
      "category": "Oliy toifa",
      "cert_series": "MMTV-PA-O",
      "cert_number": "0044770",
      "year": 2026,
      "period": "Yanvar-iyun"
    },
    {
      "num": 4,
      "region": "Navoiy viloyati",
      "district": "Karmana tumani",
      "school": "30 - sonli umumta‘lim maktabi",
      "app_id": "A-1294151",
      "full_name": "LOBAR MAMARAXIMOVA JAMOLIDDINOVNA",
      "subject": "Jismoniy tarbiya (Umumta'lim)",
      "score": 88,
      "category": "Oliy toifa",
      "cert_series": "MMTV-PA-O",
      "cert_number": "0045953",
      "year": 2026,
      "period": "Yanvar-iyun"
    },
    {
      "num": 5,
      "region": "Navoiy viloyati",
      "district": "Karmana tumani",
      "school": "7 - sonli umumta‘lim maktabi",
      "app_id": "A-1296577",
      "full_name": "JAMSHID IZZATULLAYEV SHUXRAT O‘G‘LI",
      "subject": "Matematika",
      "score": 92,
      "category": "Oliy toifa",
      "cert_series": "MMTV-PA-O",
      "cert_number": "0046154",
      "year": 2026,
      "period": "Yanvar-iyun"
    },
    {
      "num": 6,
      "region": "Navoiy viloyati",
      "district": "Karmana tumani",
      "school": "23 - sonli umumta‘lim maktabi",
      "app_id": "A-1298578",
      "full_name": "NILUFAR IBRAGIMOVA LATIF QIZI",
      "subject": "Boshlang‘ich ta‘lim",
      "score": 86,
      "category": "Oliy toifa",
      "cert_series": "MMTV-PA-O",
      "cert_number": "0046332",
      "year": 2026,
      "period": "Yanvar-iyun"
    },
    {
      "num": 7,
      "region": "Navoiy viloyati",
      "district": "Karmana tumani",
      "school": "33-sonli umumta‘lim maktabi",
      "app_id": "A-1300013",
      "full_name": "MUNISA QUDRATOVA BOZOR QIZI",
      "subject": "Jismoniy tarbiya (Umumta'lim)",
      "score": 88,
      "category": "Birinchi toifa",
      "cert_series": "MMTV-PA-I",
      "cert_number": "0226577",
      "year": 2026,
      "period": "Yanvar-iyun"
    },
    {
      "num": 8,
      "region": "Navoiy viloyati",
      "district": "Karmana tumani",
      "school": "33-sonli umumta‘lim maktabi",
      "app_id": "A-1320297",
      "full_name": "FARIDA JASUROVA ANVARJON QIZI",
      "subject": "Boshlang‘ich ta‘lim",
      "score": 88,
      "category": "Birinchi toifa",
      "cert_series": "MMTV-PA-I",
      "cert_number": "0228905",
      "year": 2026,
      "period": "Yanvar-iyun"
    },
    {
      "num": 9,
      "region": "Navoiy viloyati",
      "district": "Karmana tumani",
      "school": "27 - sonli umumta‘lim maktabi",
      "app_id": "A-1301035",
      "full_name": "GULNOZA OTAQULOVA BURXONOVNA",
      "subject": "Tarbiya",
      "score": 94,
      "category": "Oliy toifa",
      "cert_series": "MMTV-PA-O",
      "cert_number": "0046548",
      "year": 2026,
      "period": "Yanvar-iyun"
    },
    {
      "num": 10,
      "region": "Navoiy viloyati",
      "district": "Karmana tumani",
      "school": "4 - sonli IDUM",
      "app_id": "A-1320681",
      "full_name": "DILNOZA ADIZOVA MOXIDILOVNA",
      "subject": "Matematika",
      "score": 88,
      "category": "Oliy toifa",
      "cert_series": "MMTV-PA-O",
      "cert_number": "0047888",
      "year": 2026,
      "period": "Yanvar-iyun"
    },
    {
      "num": 11,
      "region": "Navoiy viloyati",
      "district": "Karmana tumani",
      "school": "Karmana tumani 2-son BMSM",
      "app_id": "A-1320888",
      "full_name": "YORQINOY AXATOVA AXRAROVNA",
      "subject": "Tasviriy san‘at",
      "score": 90,
      "category": "Oliy toifa",
      "cert_series": "MMTV-PA-O",
      "cert_number": "0047904",
      "year": 2026,
      "period": "Yanvar-iyun"
    },
    {
      "num": 12,
      "region": "Navoiy viloyati",
      "district": "Karmana tumani",
      "school": "16-maktabgacha ta'lim tashkiloti",
      "app_id": "A-1312505",
      "full_name": "NILUFAR ORIPOVA PARDAYEVNA",
      "subject": "O‘qituvchi-logoped (Maktabgacha)",
      "score": 86,
      "category": "Oliy toifa",
      "cert_series": "MMTV-PA-O",
      "cert_number": "0047362",
      "year": 2026,
      "period": "Yanvar-iyun"
    },
    {
      "num": 13,
      "region": "Navoiy viloyati",
      "district": "Karmana tumani",
      "school": "10 - sonli umumta‘lim maktabi",
      "app_id": "A-1310914",
      "full_name": "SHAXLO KOMILOVA SHERZOD QIZI",
      "subject": "Ona tili va adabiyot (oʻzbek sinflar uchun)",
      "score": 88,
      "category": "Oliy toifa",
      "cert_series": "MMTV-PA-O",
      "cert_number": "0047271",
      "year": 2026,
      "period": "Yanvar-iyun"
    },
    {
      "num": 14,
      "region": "Navoiy viloyati",
      "district": "Karmana tumani",
      "school": "32-sonli umumiy o'rta ta'lim maktabi",
      "app_id": "A-1338364",
      "full_name": "DILSORA BOBOQULOVA BOBOMUROD QIZI",
      "subject": "Ona tili va adabiyot (oʻzbek sinflar uchun)",
      "score": 86,
      "category": "Oliy toifa",
      "cert_series": "MMTV-PA-O",
      "cert_number": "0049043",
      "year": 2026,
      "period": "Yanvar-iyun"
    },
    {
      "num": 15,
      "region": "Navoiy viloyati",
      "district": "Karmana tumani",
      "school": "4 - sonli IDUM",
      "app_id": "A-1361278",
      "full_name": "DILNOZA MAJITOVA BAXRIDDIN QIZI",
      "subject": "Ona tili va adabiyot (oʻzbek sinflar uchun)",
      "score": 90,
      "category": "Oliy toifa",
      "cert_series": "MMTV-PA-O",
      "cert_number": "0050454",
      "year": 2026,
      "period": "Yanvar-iyun"
    },
    {
      "num": 16,
      "region": "Navoiy viloyati",
      "district": "Karmana tumani",
      "school": "3 - sonli umumta‘lim maktabi",
      "app_id": "A-1365659",
      "full_name": "IRODA UMAROVA TULKINOVNA",
      "subject": "Ona tili va adabiyot (oʻzbek sinflar uchun)",
      "score": 88,
      "category": "Oliy toifa",
      "cert_series": "MMTV-PA-O",
      "cert_number": "0050751",
      "year": 2026,
      "period": "Yanvar-iyun"
    },
    {
      "num": 17,
      "region": "Navoiy viloyati",
      "district": "Karmana tumani",
      "school": "6 - sonli umumta‘lim maktabi",
      "app_id": "A-1318743",
      "full_name": "SITORA JO‘RAYEVA BAXTILLO QIZI",
      "subject": "Jismoniy tarbiya (Umumta'lim)",
      "score": 87,
      "category": "Oliy toifa",
      "cert_series": "MMTV-PA-O",
      "cert_number": "0047760",
      "year": 2026,
      "period": "Yanvar-iyun"
    },
    {
      "num": 18,
      "region": "Navoiy viloyati",
      "district": "Karmana tumani",
      "school": "2 - sonli IDUM",
      "app_id": "A-1347194",
      "full_name": "IRODA IDRISOVA OBITOVNA",
      "subject": "Tarbiya",
      "score": 86,
      "category": "Oliy toifa",
      "cert_series": "MMTV-PA-O",
      "cert_number": "0049612",
      "year": 2026,
      "period": "Yanvar-iyun"
    },
    {
      "num": 19,
      "region": "Navoiy viloyati",
      "district": "Karmana tumani",
      "school": "1 - sonli umumta‘lim maktabi",
      "app_id": "A-1357791",
      "full_name": "FIRUZA ADIZOVA ADIZOVNA",
      "subject": "Tarbiya",
      "score": 92,
      "category": "Oliy toifa",
      "cert_series": "MMTV-PA-O",
      "cert_number": "0050204",
      "year": 2026,
      "period": "Yanvar-iyun"
    },
    {
      "num": 20,
      "region": "Navoiy viloyati",
      "district": "Karmana tumani",
      "school": "17 - sonli umumta‘lim maktabi",
      "app_id": "A-1348704",
      "full_name": "SHAXZOD ZOKIROV ALISHER O‘G‘LI",
      "subject": "Rus tili (milliy maktablarda)",
      "score": 92,
      "category": "Birinchi toifa",
      "cert_series": "MMTV-PA-I",
      "cert_number": "0231933",
      "year": 2026,
      "period": "Yanvar-iyun"
    },
    {
      "num": 21,
      "region": "Navoiy viloyati",
      "district": "Karmana tumani",
      "school": "22 - sonli umumta‘lim maktabi",
      "app_id": "A-1349605",
      "full_name": "GO‘ZAL RAHMATULLOYEVA OZOD QIZI",
      "subject": "Musiqa madaniyati",
      "score": 86,
      "category": "Oliy toifa",
      "cert_series": "MMTV-PA-O",
      "cert_number": "0049735",
      "year": 2026,
      "period": "Yanvar-iyun"
    },
    {
      "num": 22,
      "region": "Navoiy viloyati",
      "district": "Karmana tumani",
      "school": "31 - sonli umumta‘lim maktabi",
      "app_id": "A-1374156",
      "full_name": "RAMAZON ABDURAXMONOV ISROIL O‘G‘LI",
      "subject": "Jismoniy tarbiya (Umumta'lim)",
      "score": 86,
      "category": "Oliy toifa",
      "cert_series": "MMTV-PA-O",
      "cert_number": "0051364",
      "year": 2026,
      "period": "Yanvar-iyun"
    },
    {
      "num": 23,
      "region": "Navoiy viloyati",
      "district": "Karmana tumani",
      "school": "21 - sonli umumta‘lim maktabi",
      "app_id": "A-1368409",
      "full_name": "FARXOD RAXMONOV SADRITDINOVICH",
      "subject": "Tarix",
      "score": 92,
      "category": "Oliy toifa",
      "cert_series": "MMTV-PA-O",
      "cert_number": "0050955",
      "year": 2026,
      "period": "Yanvar-iyun"
    },
    {
      "num": 24,
      "region": "Navoiy viloyati",
      "district": "Karmana tumani",
      "school": "15 - sonli umumta‘lim maktabi",
      "app_id": "A-1427692",
      "full_name": "IRODA HAZRATOVA ASATILLO QIZI",
      "subject": "Ona tili va adabiyot (oʻzbek sinflar uchun)",
      "score": 94,
      "category": "Birinchi toifa",
      "cert_series": "MMTV-PA-I",
      "cert_number": "0240503",
      "year": 2026,
      "period": "Yanvar-iyun"
    },
    {
      "num": 25,
      "region": "Navoiy viloyati",
      "district": "Karmana tumani",
      "school": "13 - sonli umumta‘lim maktabi",
      "app_id": "A-1381339",
      "full_name": "ELDOR SAFAROV ASROR O‘G‘LI",
      "subject": "Fizika",
      "score": 96,
      "category": "Oliy toifa",
      "cert_series": "MMTV-PA-O",
      "cert_number": "0051872",
      "year": 2026,
      "period": "Yanvar-iyun"
    },
    {
      "num": 26,
      "region": "Navoiy viloyati",
      "district": "Karmana tumani",
      "school": "31 - sonli umumta‘lim maktabi",
      "app_id": "A-1388283",
      "full_name": "ZARNIGOR BAXRIDDINOVA BAXSHULLO QIZI",
      "subject": "Jismoniy tarbiya (Umumta'lim)",
      "score": 86,
      "category": "Birinchi toifa",
      "cert_series": "MMTV-PA-I",
      "cert_number": "0236257",
      "year": 2026,
      "period": "Yanvar-iyun"
    },
    {
      "num": 27,
      "region": "Navoiy viloyati",
      "district": "Karmana tumani",
      "school": "16 - sonli umumta‘lim maktabi",
      "app_id": "A-1399278",
      "full_name": "MARG‘UBA RAJABOVA FARXODOVNA",
      "subject": "Musiqa madaniyati",
      "score": 90,
      "category": "Oliy toifa",
      "cert_series": "MMTV-PA-O",
      "cert_number": "0052992",
      "year": 2026,
      "period": "Yanvar-iyun"
    },
    {
      "num": 28,
      "region": "Navoiy viloyati",
      "district": "Karmana tumani",
      "school": "8 - sonli umumta‘lim maktabi",
      "app_id": "A-1411173",
      "full_name": "ULUG‘BEK PIRMATOV MURODILOYEVICH",
      "subject": "Musiqa madaniyati",
      "score": 86,
      "category": "Oliy toifa",
      "cert_series": "MMTV-PA-O",
      "cert_number": "0053664",
      "year": 2026,
      "period": "Yanvar-iyun"
    },
    {
      "num": 29,
      "region": "Navoiy viloyati",
      "district": "Karmana tumani",
      "school": "33-sonli umumta‘lim maktabi",
      "app_id": "A-1416728",
      "full_name": "SARVINOZ SOLIYEVA SULTON QIZI",
      "subject": "Ona tili va adabiyot (oʻzbek sinflar uchun)",
      "score": 86,
      "category": "Oliy toifa",
      "cert_series": "MMTV-PA-O",
      "cert_number": "0053934",
      "year": 2026,
      "period": "Yanvar-iyun"
    },
    {
      "num": 30,
      "region": "Navoiy viloyati",
      "district": "Karmana tumani",
      "school": "7 - sonli umumta‘lim maktabi",
      "app_id": "A-1472328",
      "full_name": "NARGIZA BAXRONOVA BAXTIYOROVNA",
      "subject": "Boshlang‘ich ta‘lim",
      "score": 86,
      "category": "Oliy toifa",
      "cert_series": "MMTV-PA-O",
      "cert_number": "0057356",
      "year": 2026,
      "period": "Yanvar-iyun"
    },
    {
      "num": 31,
      "region": "Navoiy viloyati",
      "district": "Karmana tumani",
      "school": "15 - sonli umumta‘lim maktabi",
      "app_id": "A-1479868",
      "full_name": "GULHAYO XOLDORALIYEVA RAVSHAN QIZI",
      "subject": "Musiqa madaniyati",
      "score": 89,
      "category": "Oliy toifa",
      "cert_series": "MMTV-PA-O",
      "cert_number": "0057853",
      "year": 2026,
      "period": "Yanvar-iyun"
    },
    {
      "num": 32,
      "region": "Navoiy viloyati",
      "district": "Karmana tumani",
      "school": "28 - sonli umumta‘lim maktabi",
      "app_id": "A-1442656",
      "full_name": "MARJONA O‘RINOVA SAYFULLA QIZI",
      "subject": "Rus tili (milliy maktablarda)",
      "score": 90,
      "category": "Oliy toifa",
      "cert_series": "MMTV-PA-O",
      "cert_number": "0055568",
      "year": 2026,
      "period": "Yanvar-iyun"
    },
    {
      "num": 33,
      "region": "Navoiy viloyati",
      "district": "Karmana tumani",
      "school": "33-sonli umumta‘lim maktabi",
      "app_id": "A-1537703",
      "full_name": "MURODULLA ASTANOV ZIYADULLAYEVICH",
      "subject": "Jismoniy tarbiya (Umumta'lim)",
      "score": 86,
      "category": "Birinchi toifa",
      "cert_series": "MMTV-PA-I",
      "cert_number": "0250953",
      "year": 2026,
      "period": "Yanvar-iyun"
    },
    {
      "num": 34,
      "region": "Navoiy viloyati",
      "district": "Karmana tumani",
      "school": "Navoiy Rising",
      "app_id": "A-1439207",
      "full_name": "DILNOZA ISLOMOVA QUVONDIQ QIZI",
      "subject": "Ingliz tili (Umumta'lim)",
      "score": 92,
      "category": "Birinchi toifa",
      "cert_series": "MMTV-PA-I",
      "cert_number": "0241785",
      "year": 2026,
      "period": "Yanvar-iyun"
    },
    {
      "num": 35,
      "region": "Navoiy viloyati",
      "district": "Karmana tumani",
      "school": "4 - sonli IDUM",
      "app_id": "A-1547947",
      "full_name": "IBODULLO IKROMOV FURQATOVICH",
      "subject": "Jismoniy tarbiya (Umumta'lim)",
      "score": 87,
      "category": "Oliy toifa",
      "cert_series": "MMTV-PA-O",
      "cert_number": "0061107",
      "year": 2026,
      "period": "Yanvar-iyun"
    },
    {
      "num": 36,
      "region": "Navoiy viloyati",
      "district": "Karmana tumani",
      "school": "2 - sonli IDUM",
      "app_id": "A-1448888",
      "full_name": "DILOROM NIGMATOVA AZIMOVNA",
      "subject": "Ona tili va adabiyot (oʻzbek sinflar uchun)",
      "score": 88,
      "category": "Oliy toifa",
      "cert_series": "MMTV-PA-O",
      "cert_number": "0055951",
      "year": 2026,
      "period": "Yanvar-iyun"
    },
    {
      "num": 37,
      "region": "Navoiy viloyati",
      "district": "Karmana tumani",
      "school": "19 - sonli umumta‘lim maktabi",
      "app_id": "A-1477956",
      "full_name": "SHERZOD SHODIYEV MAXMUDJON O‘G‘LI",
      "subject": "Fizika",
      "score": 86,
      "category": "Oliy toifa",
      "cert_series": "MMTV-PA-O",
      "cert_number": "0057731",
      "year": 2026,
      "period": "Yanvar-iyun"
    },
    {
      "num": 38,
      "region": "Navoiy viloyati",
      "district": "Karmana tumani",
      "school": "19 - sonli umumta‘lim maktabi",
      "app_id": "A-1543423",
      "full_name": "MAFTUNA ESHQOBILOVA FARXOD QIZI",
      "subject": "Ona tili va adabiyot (oʻzbek sinflar uchun)",
      "score": 86,
      "category": "Oliy toifa",
      "cert_series": "MMTV-PA-O",
      "cert_number": "0060891",
      "year": 2026,
      "period": "Yanvar-iyun"
    }
  ]
}""")


# Yaxlit ichki WebApp sahifalari (hech qanday qo'shimcha HTML fayl talab qilinmaydi)
EMBEDDED_TEACHER_HTML_B64 = (
    "PCFET0NUWVBFIGh0bWw+CjxodG1sIGxhbmc9InV6Ij4KPGhlYWQ+CjxtZXRhIGNoYXJzZXQ9IlVURi04Ij4KPG1ldGEgbmFtZT0i"
    "dmlld3BvcnQiIGNvbnRlbnQ9IndpZHRoPWRldmljZS13aWR0aCwgaW5pdGlhbC1zY2FsZT0xLjAiPgo8dGl0bGU+S2FybWFuYSBU"
    "YSdsaW0g4oCUIFBlZGFnb2dsYXIgQXR0ZXN0YXRzaXlhc2kgV2ViIFBsYXRmb3JtYXNpPC90aXRsZT4KPHN0eWxlPgogIDpyb290"
    "IHsKICAgIC0tYmc6ICNmNGY3ZmI7CiAgICAtLXN1cmZhY2U6ICNmZmZmZmY7CiAgICAtLXN1cmZhY2UtMjogI2VlZjJmODsKICAg"
    "IC0tbmF2eTogIzBmMzQ2MDsKICAgIC0tbmF2eS0yOiAjMTY0YjhhOwogICAgLS1nb2xkOiAjYzlhMjI3OwogICAgLS1ncmVlbjog"
    "IzE1ODAzZDsKICAgIC0tZ3JlZW4tYmc6ICNkY2ZjZTc7CiAgICAtLWFtYmVyOiAjYjQ1MzA5OwogICAgLS1hbWJlci1iZzogI2Zl"
    "ZjNjNzsKICAgIC0tcmVkOiAjYjkxYzFjOwogICAgLS1yZWQtYmc6ICNmZWUyZTI7CiAgICAtLXRleHQ6ICMwZjE3MmE7CiAgICAt"
    "LW11dGVkOiAjNDc1NTY5OwogICAgLS1ib3JkZXI6ICNkOGUxZWU7CiAgICAtLXJhZGl1czogMTRweDsKICAgIC0tc2hhZG93OiAw"
    "IDhweCAyNHB4IHJnYmEoMTUsIDUyLCA5NiwgMC4wOCk7CiAgfQogICogeyBib3gtc2l6aW5nOiBib3JkZXItYm94OyBtYXJnaW46"
    "IDA7IHBhZGRpbmc6IDA7IH0KICBib2R5IHsKICAgIGZvbnQtZmFtaWx5OiAtYXBwbGUtc3lzdGVtLCBCbGlua01hY1N5c3RlbUZv"
    "bnQsICJTZWdvZSBVSSIsIFJvYm90bywgQXJpYWwsIHNhbnMtc2VyaWY7CiAgICBiYWNrZ3JvdW5kOiB2YXIoLS1iZyk7CiAgICBj"
    "b2xvcjogdmFyKC0tdGV4dCk7CiAgICBsaW5lLWhlaWdodDogMS41OwogICAgcGFkZGluZy1ib3R0b206IDQwcHg7CiAgfQogIC50"
    "b3BiYXIgewogICAgYmFja2dyb3VuZDogbGluZWFyLWdyYWRpZW50KDEzNWRlZywgdmFyKC0tbmF2eSksIHZhcigtLW5hdnktMikp"
    "OwogICAgY29sb3I6ICNmZmY7CiAgICBwYWRkaW5nOiAxNnB4IDIwcHg7CiAgICBib3gtc2hhZG93OiB2YXIoLS1zaGFkb3cpOwog"
    "ICAgcG9zaXRpb246IHN0aWNreTsKICAgIHRvcDogMDsKICAgIHotaW5kZXg6IDUwOwogIH0KICAudG9wYmFyLWlubmVyIHsKICAg"
    "IG1heC13aWR0aDogMTEyMHB4OwogICAgbWFyZ2luOiAwIGF1dG87CiAgICBkaXNwbGF5OiBmbGV4OwogICAgZmxleC13cmFwOiB3"
    "cmFwOwogICAganVzdGlmeS1jb250ZW50OiBzcGFjZS1iZXR3ZWVuOwogICAgYWxpZ24taXRlbXM6IGNlbnRlcjsKICAgIGdhcDog"
    "MTJweDsKICB9CiAgLmJyYW5kIGgxIHsgZm9udC1zaXplOiAxOHB4OyBmb250LXdlaWdodDogNzAwOyBsZXR0ZXItc3BhY2luZzog"
    "LTAuMDFlbTsgfQogIC5icmFuZCBwIHsgZm9udC1zaXplOiAxMnB4OyBjb2xvcjogI2RiZWFmZTsgbWFyZ2luLXRvcDogMnB4OyB9"
    "CiAgLnVzZXItcGlsbCB7CiAgICBkaXNwbGF5OiBmbGV4OwogICAgYWxpZ24taXRlbXM6IGNlbnRlcjsKICAgIGdhcDogMTBweDsK"
    "ICAgIGJhY2tncm91bmQ6IHJnYmEoMjU1LDI1NSwyNTUsMC4xNCk7CiAgICBib3JkZXI6IDFweCBzb2xpZCByZ2JhKDI1NSwyNTUs"
    "MjU1LDAuMjIpOwogICAgcGFkZGluZzogNnB4IDEycHg7CiAgICBib3JkZXItcmFkaXVzOiA5OTlweDsKICAgIGZvbnQtc2l6ZTog"
    "MTIuNXB4OwogIH0KICAudXNlci1waWxsIGJ1dHRvbiB7CiAgICBiYWNrZ3JvdW5kOiByZ2JhKDI1NSwyNTUsMjU1LDAuMjIpOwog"
    "ICAgYm9yZGVyOiBub25lOwogICAgY29sb3I6ICNmZmY7CiAgICBwYWRkaW5nOiA0cHggMTBweDsKICAgIGJvcmRlci1yYWRpdXM6"
    "IDk5OXB4OwogICAgZm9udC1zaXplOiAxMS41cHg7CiAgICBjdXJzb3I6IHBvaW50ZXI7CiAgICBmb250LXdlaWdodDogNjAwOwog"
    "IH0KICAuY29udGFpbmVyIHsgbWF4LXdpZHRoOiAxMTIwcHg7IG1hcmdpbjogMjBweCBhdXRvOyBwYWRkaW5nOiAwIDE2cHg7IH0K"
    "ICAuY2FyZCB7CiAgICBiYWNrZ3JvdW5kOiB2YXIoLS1zdXJmYWNlKTsKICAgIGJvcmRlcjogMXB4IHNvbGlkIHZhcigtLWJvcmRl"
    "cik7CiAgICBib3JkZXItcmFkaXVzOiB2YXIoLS1yYWRpdXMpOwogICAgcGFkZGluZzogMjBweDsKICAgIGJveC1zaGFkb3c6IHZh"
    "cigtLXNoYWRvdyk7CiAgICBtYXJnaW4tYm90dG9tOiAxOHB4OwogIH0KICAuaGVyby1ncmlkIHsKICAgIGRpc3BsYXk6IGdyaWQ7"
    "CiAgICBncmlkLXRlbXBsYXRlLWNvbHVtbnM6IHJlcGVhdChhdXRvLWZpdCwgbWlubWF4KDIzNXB4LCAxZnIpKTsKICAgIGdhcDog"
    "MTRweDsKICAgIG1hcmdpbi10b3A6IDE0cHg7CiAgfQogIC5tb2RlLWJ0biB7CiAgICB0ZXh0LWFsaWduOiBsZWZ0OwogICAgYmFj"
    "a2dyb3VuZDogdmFyKC0tc3VyZmFjZSk7CiAgICBib3JkZXI6IDEuNXB4IHNvbGlkIHZhcigtLWJvcmRlcik7CiAgICBib3JkZXIt"
    "cmFkaXVzOiB2YXIoLS1yYWRpdXMpOwogICAgcGFkZGluZzogMThweDsKICAgIGN1cnNvcjogcG9pbnRlcjsKICAgIHRyYW5zaXRp"
    "b246IGFsbCAwLjE4cyBlYXNlOwogICAgZGlzcGxheTogZmxleDsKICAgIGZsZXgtZGlyZWN0aW9uOiBjb2x1bW47CiAgICBnYXA6"
    "IDhweDsKICAgIGJveC1zaGFkb3c6IDAgM3B4IDEwcHggcmdiYSgxNSwgNTIsIDk2LCAwLjA0KTsKICB9CiAgLm1vZGUtYnRuOmhv"
    "dmVyIHsKICAgIGJvcmRlci1jb2xvcjogdmFyKC0tbmF2eS0yKTsKICAgIHRyYW5zZm9ybTogdHJhbnNsYXRlWSgtMnB4KTsKICAg"
    "IGJveC1zaGFkb3c6IDAgMTBweCAyMnB4IHJnYmEoMTUsIDUyLCA5NiwgMC4xKTsKICB9CiAgLm1vZGUtaWNvbiB7IGZvbnQtc2l6"
    "ZTogMjRweDsgfQogIC5tb2RlLXRpdGxlIHsgZm9udC1zaXplOiAxNS41cHg7IGZvbnQtd2VpZ2h0OiA3MDA7IGNvbG9yOiB2YXIo"
    "LS1uYXZ5KTsgfQogIC5tb2RlLW1ldGEgeyBmb250LXNpemU6IDEyLjVweDsgY29sb3I6IHZhcigtLW11dGVkKTsgfQogIC5tb2Rl"
    "LXRhZyB7CiAgICBhbGlnbi1zZWxmOiBmbGV4LXN0YXJ0OwogICAgZm9udC1zaXplOiAxMXB4OwogICAgZm9udC13ZWlnaHQ6IDcw"
    "MDsKICAgIHBhZGRpbmc6IDNweCA5cHg7CiAgICBib3JkZXItcmFkaXVzOiA5OTlweDsKICAgIGJhY2tncm91bmQ6ICNlMGVjZmY7"
    "CiAgICBjb2xvcjogdmFyKC0tbmF2eSk7CiAgICBtYXJnaW4tdG9wOiBhdXRvOwogIH0KICAubW9kZS1idG4uZ29sZC1jYXJkIHsg"
    "Ym9yZGVyLWNvbG9yOiAjZTZjZjdhOyBiYWNrZ3JvdW5kOiBsaW5lYXItZ3JhZGllbnQoMTgwZGVnLCAjZmZmZGY1LCAjZmZmZmZm"
    "KTsgfQogIC5tb2RlLWJ0bi5nb2xkLWNhcmQgLm1vZGUtdGFnIHsgYmFja2dyb3VuZDogdmFyKC0tYW1iZXItYmcpOyBjb2xvcjog"
    "dmFyKC0tYW1iZXIpOyB9CiAgLmJ0biB7CiAgICBkaXNwbGF5OiBpbmxpbmUtZmxleDsKICAgIGFsaWduLWl0ZW1zOiBjZW50ZXI7"
    "CiAgICBqdXN0aWZ5LWNvbnRlbnQ6IGNlbnRlcjsKICAgIGdhcDogNnB4OwogICAgcGFkZGluZzogMTBweCAxNnB4OwogICAgYm9y"
    "ZGVyLXJhZGl1czogMTBweDsKICAgIGJvcmRlcjogMXB4IHNvbGlkIHRyYW5zcGFyZW50OwogICAgZm9udC1zaXplOiAxNHB4Owog"
    "ICAgZm9udC13ZWlnaHQ6IDYwMDsKICAgIGN1cnNvcjogcG9pbnRlcjsKICAgIHRyYW5zaXRpb246IDAuMTVzIGVhc2U7CiAgfQog"
    "IC5idG4tcHJpbWFyeSB7IGJhY2tncm91bmQ6IHZhcigtLW5hdnkpOyBjb2xvcjogI2ZmZjsgfQogIC5idG4tcHJpbWFyeTpob3Zl"
    "ciB7IGJhY2tncm91bmQ6IHZhcigtLW5hdnktMik7IH0KICAuYnRuLXNlY29uZGFyeSB7IGJhY2tncm91bmQ6IHZhcigtLXN1cmZh"
    "Y2UtMik7IGNvbG9yOiB2YXIoLS1uYXZ5KTsgYm9yZGVyLWNvbG9yOiB2YXIoLS1ib3JkZXIpOyB9CiAgLmJ0bi1zZWNvbmRhcnk6"
    "aG92ZXIgeyBiYWNrZ3JvdW5kOiAjZTJlOGYwOyB9CiAgLmJ0bi1kYW5nZXIgeyBiYWNrZ3JvdW5kOiB2YXIoLS1yZWQtYmcpOyBj"
    "b2xvcjogdmFyKC0tcmVkKTsgYm9yZGVyLWNvbG9yOiAjZmVjYWNhOyB9CiAgLmJ0bi1zdWNjZXNzIHsgYmFja2dyb3VuZDogdmFy"
    "KC0tZ3JlZW4pOyBjb2xvcjogI2ZmZjsgfQogIC5mb3JtLWdyaWQgeyBkaXNwbGF5OiBncmlkOyBncmlkLXRlbXBsYXRlLWNvbHVt"
    "bnM6IHJlcGVhdChhdXRvLWZpdCwgbWlubWF4KDIyMHB4LCAxZnIpKTsgZ2FwOiAxNHB4OyBtYXJnaW4tdG9wOiAxNHB4OyB9CiAg"
    "bGFiZWwgeyBkaXNwbGF5OiBibG9jazsgZm9udC1zaXplOiAxMi41cHg7IGZvbnQtd2VpZ2h0OiA2MDA7IGNvbG9yOiB2YXIoLS1t"
    "dXRlZCk7IG1hcmdpbi1ib3R0b206IDZweDsgfQogIGlucHV0LCBzZWxlY3QsIHRleHRhcmVhIHsKICAgIHdpZHRoOiAxMDAlOwog"
    "ICAgcGFkZGluZzogMTBweCAxMnB4OwogICAgYm9yZGVyOiAxcHggc29saWQgdmFyKC0tYm9yZGVyKTsKICAgIGJvcmRlci1yYWRp"
    "dXM6IDEwcHg7CiAgICBmb250LXNpemU6IDE0cHg7CiAgICBiYWNrZ3JvdW5kOiAjZmZmOwogICAgY29sb3I6IHZhcigtLXRleHQp"
    "OwogIH0KICBpbnB1dDpmb2N1cywgc2VsZWN0OmZvY3VzLCB0ZXh0YXJlYTpmb2N1cyB7IG91dGxpbmU6IG5vbmU7IGJvcmRlci1j"
    "b2xvcjogdmFyKC0tbmF2eS0yKTsgYm94LXNoYWRvdzogMCAwIDAgM3B4IHJnYmEoMjIsNzUsMTM4LDAuMTIpOyB9CiAgLm5hdi10"
    "YWJzIHsgZGlzcGxheTogZmxleDsgZmxleC13cmFwOiB3cmFwOyBnYXA6IDhweDsgbWFyZ2luLWJvdHRvbTogMTZweDsgfQogIC50"
    "YWItYnRuIHsKICAgIHBhZGRpbmc6IDhweCAxNHB4OwogICAgYm9yZGVyLXJhZGl1czogOTk5cHg7CiAgICBib3JkZXI6IDFweCBz"
    "b2xpZCB2YXIoLS1ib3JkZXIpOwogICAgYmFja2dyb3VuZDogdmFyKC0tc3VyZmFjZSk7CiAgICBjb2xvcjogdmFyKC0tbXV0ZWQp"
    "OwogICAgZm9udC13ZWlnaHQ6IDYwMDsKICAgIGZvbnQtc2l6ZTogMTNweDsKICAgIGN1cnNvcjogcG9pbnRlcjsKICB9CiAgLnRh"
    "Yi1idG4uYWN0aXZlIHsgYmFja2dyb3VuZDogdmFyKC0tbmF2eSk7IGNvbG9yOiAjZmZmOyBib3JkZXItY29sb3I6IHZhcigtLW5h"
    "dnkpOyB9CiAgLmtwaS1yb3cgeyBkaXNwbGF5OiBncmlkOyBncmlkLXRlbXBsYXRlLWNvbHVtbnM6IHJlcGVhdChhdXRvLWZpdCwg"
    "bWlubWF4KDE1MHB4LCAxZnIpKTsgZ2FwOiAxMnB4OyBtYXJnaW4tYm90dG9tOiAxOHB4OyB9CiAgLmtwaSB7CiAgICBiYWNrZ3Jv"
    "dW5kOiB2YXIoLS1zdXJmYWNlKTsKICAgIGJvcmRlcjogMXB4IHNvbGlkIHZhcigtLWJvcmRlcik7CiAgICBib3JkZXItcmFkaXVz"
    "OiAxMnB4OwogICAgcGFkZGluZzogMTRweDsKICB9CiAgLmtwaSAuay1sYWJlbCB7IGZvbnQtc2l6ZTogMTJweDsgY29sb3I6IHZh"
    "cigtLW11dGVkKTsgZm9udC13ZWlnaHQ6IDYwMDsgfQogIC5rcGkgLmstdmFsIHsgZm9udC1zaXplOiAyNHB4OyBmb250LXdlaWdo"
    "dDogODAwOyBjb2xvcjogdmFyKC0tbmF2eSk7IG1hcmdpbi10b3A6IDRweDsgfQogIC5rcGkuZ3JlZW4gLmstdmFsIHsgY29sb3I6"
    "IHZhcigtLWdyZWVuKTsgfQogIC5rcGkuYW1iZXIgLmstdmFsIHsgY29sb3I6IHZhcigtLWFtYmVyKTsgfQogIC5rcGkucmVkIC5r"
    "LXZhbCB7IGNvbG9yOiB2YXIoLS1yZWQpOyB9CiAgLmNoYXJ0LWdyaWQgeyBkaXNwbGF5OiBncmlkOyBncmlkLXRlbXBsYXRlLWNv"
    "bHVtbnM6IHJlcGVhdChhdXRvLWZpdCwgbWlubWF4KDMyMHB4LCAxZnIpKTsgZ2FwOiAxNnB4OyBtYXJnaW4tYm90dG9tOiAxOHB4"
    "OyB9CiAgLmNoYXJ0LWJveCB7CiAgICBiYWNrZ3JvdW5kOiB2YXIoLS1zdXJmYWNlKTsKICAgIGJvcmRlcjogMXB4IHNvbGlkIHZh"
    "cigtLWJvcmRlcik7CiAgICBib3JkZXItcmFkaXVzOiAxMnB4OwogICAgcGFkZGluZzogMTZweDsKICB9CiAgLmNoYXJ0LWJveCBo"
    "MyB7IGZvbnQtc2l6ZTogMTQuNXB4OyBjb2xvcjogdmFyKC0tbmF2eSk7IG1hcmdpbi1ib3R0b206IDEycHg7IH0KICAudGFibGUt"
    "d3JhcCB7IG92ZXJmbG93LXg6IGF1dG87IGJvcmRlcjogMXB4IHNvbGlkIHZhcigtLWJvcmRlcik7IGJvcmRlci1yYWRpdXM6IDEy"
    "cHg7IH0KICB0YWJsZSB7IHdpZHRoOiAxMDAlOyBib3JkZXItY29sbGFwc2U6IGNvbGxhcHNlOyBmb250LXNpemU6IDEyLjhweDsg"
    "YmFja2dyb3VuZDogI2ZmZjsgfQogIHRoLCB0ZCB7IHBhZGRpbmc6IDlweCAxMHB4OyBib3JkZXItYm90dG9tOiAxcHggc29saWQg"
    "I2U3ZWRmNTsgdGV4dC1hbGlnbjogbGVmdDsgd2hpdGUtc3BhY2U6IG5vd3JhcDsgfQogIHRoIHsgYmFja2dyb3VuZDogdmFyKC0t"
    "bmF2eSk7IGNvbG9yOiAjZmZmOyBmb250LXdlaWdodDogNjAwOyBwb3NpdGlvbjogc3RpY2t5OyB0b3A6IDA7IH0KICB0cjpob3Zl"
    "ciB0ZCB7IGJhY2tncm91bmQ6ICNmOGZiZmY7IH0KICB0ci5oaWdobGlnaHQtc2Nob29sIHRkIHsgYmFja2dyb3VuZDogI2ZlZjlj"
    "MyAhaW1wb3J0YW50OyBmb250LXdlaWdodDogNjAwOyB9CiAgLmJhZGdlIHsKICAgIGRpc3BsYXk6IGlubGluZS1ibG9jazsKICAg"
    "IHBhZGRpbmc6IDJweCA4cHg7CiAgICBib3JkZXItcmFkaXVzOiA5OTlweDsKICAgIGZvbnQtc2l6ZTogMTFweDsKICAgIGZvbnQt"
    "d2VpZ2h0OiA3MDA7CiAgfQogIC5iLWdyZWVuIHsgYmFja2dyb3VuZDogdmFyKC0tZ3JlZW4tYmcpOyBjb2xvcjogdmFyKC0tZ3Jl"
    "ZW4pOyB9CiAgLmItYmx1ZSB7IGJhY2tncm91bmQ6ICNkYmVhZmU7IGNvbG9yOiAjMWQ0ZWQ4OyB9CiAgLmItYW1iZXIgeyBiYWNr"
    "Z3JvdW5kOiB2YXIoLS1hbWJlci1iZyk7IGNvbG9yOiB2YXIoLS1hbWJlcik7IH0KICAuYi1yZWQgeyBiYWNrZ3JvdW5kOiB2YXIo"
    "LS1yZWQtYmcpOyBjb2xvcjogdmFyKC0tcmVkKTsgfQogIC8qIFF1aXogVUkgKi8KICAucXVpei1oZWFkZXIgewogICAgZGlzcGxh"
    "eTogZmxleDsKICAgIGZsZXgtd3JhcDogd3JhcDsKICAgIGp1c3RpZnktY29udGVudDogc3BhY2UtYmV0d2VlbjsKICAgIGFsaWdu"
    "LWl0ZW1zOiBjZW50ZXI7CiAgICBnYXA6IDEwcHg7CiAgICBwYWRkaW5nLWJvdHRvbTogMTJweDsKICAgIGJvcmRlci1ib3R0b206"
    "IDFweCBzb2xpZCB2YXIoLS1ib3JkZXIpOwogICAgbWFyZ2luLWJvdHRvbTogMTRweDsKICB9CiAgLnRpbWVyLWJveCB7CiAgICBm"
    "b250LWZhbWlseTogdWktbW9ub3NwYWNlLCBTRk1vbm8tUmVndWxhciwgTWVubG8sIG1vbm9zcGFjZTsKICAgIGZvbnQtc2l6ZTog"
    "MTZweDsKICAgIGZvbnQtd2VpZ2h0OiA4MDA7CiAgICBwYWRkaW5nOiA2cHggMTJweDsKICAgIGJvcmRlci1yYWRpdXM6IDEwcHg7"
    "CiAgICBiYWNrZ3JvdW5kOiAjZTBlY2ZmOwogICAgY29sb3I6IHZhcigtLW5hdnkpOwogIH0KICAudGltZXItYm94LmxvdyB7IGJh"
    "Y2tncm91bmQ6IHZhcigtLXJlZC1iZyk7IGNvbG9yOiB2YXIoLS1yZWQpOyB9CiAgLnByb2dyZXNzLWJhciB7IGhlaWdodDogOHB4"
    "OyBiYWNrZ3JvdW5kOiB2YXIoLS1zdXJmYWNlLTIpOyBib3JkZXItcmFkaXVzOiA5OTlweDsgb3ZlcmZsb3c6IGhpZGRlbjsgbWFy"
    "Z2luLWJvdHRvbTogMTZweDsgfQogIC5wcm9ncmVzcy1maWxsIHsgaGVpZ2h0OiAxMDAlOyBiYWNrZ3JvdW5kOiBsaW5lYXItZ3Jh"
    "ZGllbnQoOTBkZWcsIHZhcigtLW5hdnkpLCAjMjU2M2ViKTsgdHJhbnNpdGlvbjogd2lkdGggMC4ycyBlYXNlOyB9CiAgLnEtYmxv"
    "Y2stdGFnIHsgZm9udC1zaXplOiAxMS41cHg7IGZvbnQtd2VpZ2h0OiA3MDA7IGNvbG9yOiB2YXIoLS1uYXZ5LTIpOyBiYWNrZ3Jv"
    "dW5kOiAjZWZmNmZmOyBib3JkZXI6IDFweCBzb2xpZCAjYmZkYmZlOyBkaXNwbGF5OiBpbmxpbmUtYmxvY2s7IHBhZGRpbmc6IDNw"
    "eCAxMHB4OyBib3JkZXItcmFkaXVzOiA5OTlweDsgbWFyZ2luLWJvdHRvbTogMTBweDsgfQogIC5xLXRleHQgeyBmb250LXNpemU6"
    "IDE2cHg7IGZvbnQtd2VpZ2h0OiA2MDA7IG1hcmdpbi1ib3R0b206IDE2cHg7IGxpbmUtaGVpZ2h0OiAxLjU7IH0KICAub3B0aW9u"
    "cyB7IGRpc3BsYXk6IGZsZXg7IGZsZXgtZGlyZWN0aW9uOiBjb2x1bW47IGdhcDogMTBweDsgfQogIC5vcHQtYnRuIHsKICAgIHRl"
    "eHQtYWxpZ246IGxlZnQ7CiAgICBwYWRkaW5nOiAxMnB4IDE0cHg7CiAgICBib3JkZXItcmFkaXVzOiAxMXB4OwogICAgYm9yZGVy"
    "OiAxLjVweCBzb2xpZCB2YXIoLS1ib3JkZXIpOwogICAgYmFja2dyb3VuZDogI2ZmZjsKICAgIGN1cnNvcjogcG9pbnRlcjsKICAg"
    "IGZvbnQtc2l6ZTogMTRweDsKICAgIHRyYW5zaXRpb246IDAuMTRzOwogIH0KICAub3B0LWJ0bjpob3ZlciB7IGJvcmRlci1jb2xv"
    "cjogdmFyKC0tbmF2eS0yKTsgYmFja2dyb3VuZDogI2Y4ZmJmZjsgfQogIC5vcHQtYnRuLnNlbGVjdGVkIHsgYm9yZGVyLWNvbG9y"
    "OiB2YXIoLS1uYXZ5KTsgYmFja2dyb3VuZDogI2U4ZjBmZTsgZm9udC13ZWlnaHQ6IDYwMDsgfQogIC5wYWxldHRlIHsgZGlzcGxh"
    "eTogZmxleDsgZmxleC13cmFwOiB3cmFwOyBnYXA6IDZweDsgbWFyZ2luLXRvcDogMTZweDsgcGFkZGluZy10b3A6IDE0cHg7IGJv"
    "cmRlci10b3A6IDFweCBzb2xpZCB2YXIoLS1ib3JkZXIpOyB9CiAgLnAtZG90IHsKICAgIHdpZHRoOiAzMnB4OyBoZWlnaHQ6IDMy"
    "cHg7CiAgICBib3JkZXItcmFkaXVzOiA4cHg7CiAgICBib3JkZXI6IDFweCBzb2xpZCB2YXIoLS1ib3JkZXIpOwogICAgYmFja2dy"
    "b3VuZDogI2ZmZjsKICAgIGZvbnQtc2l6ZTogMTJweDsKICAgIGZvbnQtd2VpZ2h0OiA2MDA7CiAgICBjdXJzb3I6IHBvaW50ZXI7"
    "CiAgfQogIC5wLWRvdC5hbnN3ZXJlZCB7IGJhY2tncm91bmQ6IHZhcigtLWdyZWVuLWJnKTsgYm9yZGVyLWNvbG9yOiAjODZlZmFj"
    "OyBjb2xvcjogdmFyKC0tZ3JlZW4pOyB9CiAgLnAtZG90LmN1cnJlbnQgeyBiYWNrZ3JvdW5kOiB2YXIoLS1uYXZ5KTsgY29sb3I6"
    "ICNmZmY7IGJvcmRlci1jb2xvcjogdmFyKC0tbmF2eSk7IH0KICAuaGlkZGVuIHsgZGlzcGxheTogbm9uZSAhaW1wb3J0YW50OyB9"
    "CiAgLmluZm8tYmFubmVyIHsKICAgIGJhY2tncm91bmQ6ICNmMGY3ZmY7CiAgICBib3JkZXItbGVmdDogNHB4IHNvbGlkIHZhcigt"
    "LW5hdnktMik7CiAgICBwYWRkaW5nOiAxMnB4IDE0cHg7CiAgICBib3JkZXItcmFkaXVzOiA4cHg7CiAgICBmb250LXNpemU6IDEz"
    "cHg7CiAgICBjb2xvcjogdmFyKC0tdGV4dCk7CiAgICBtYXJnaW4tYm90dG9tOiAxNHB4OwogIH0KICAuY3JpdGVyaWEtZ3JpZCB7"
    "IGRpc3BsYXk6IGdyaWQ7IGdyaWQtdGVtcGxhdGUtY29sdW1uczogcmVwZWF0KGF1dG8tZml0LCBtaW5tYXgoMTc1cHgsIDFmcikp"
    "OyBnYXA6IDEwcHg7IG1hcmdpbi10b3A6IDEycHg7IH0KICAuY3JpdGVyaWEtaXRlbSB7CiAgICBib3JkZXI6IDFweCBzb2xpZCB2"
    "YXIoLS1ib3JkZXIpOwogICAgYm9yZGVyLXJhZGl1czogMTBweDsKICAgIHBhZGRpbmc6IDEwcHggMTJweDsKICAgIGJhY2tncm91"
    "bmQ6ICNmYWZjZmY7CiAgICBmb250LXNpemU6IDEyLjVweDsKICB9CiAgLmNyaXRlcmlhLWl0ZW0gc3Ryb25nIHsgZGlzcGxheTog"
    "YmxvY2s7IGNvbG9yOiB2YXIoLS1uYXZ5KTsgZm9udC1zaXplOiAxNHB4OyB9CiAgLmZvb3Rlci1hY3Rpb25zIHsgZGlzcGxheTog"
    "ZmxleDsgZmxleC13cmFwOiB3cmFwOyBqdXN0aWZ5LWNvbnRlbnQ6IHNwYWNlLWJldHdlZW47IGdhcDogMTBweDsgbWFyZ2luLXRv"
    "cDogMThweDsgfQogIEBtZWRpYSAobWF4LXdpZHRoOiA2NDBweCkgewogICAgLnRvcGJhciBoMSB7IGZvbnQtc2l6ZTogMTZweDsg"
    "fQogICAgLmNvbnRhaW5lciB7IHBhZGRpbmc6IDAgMTJweDsgfQogICAgLmNhcmQgeyBwYWRkaW5nOiAxNXB4OyB9CiAgfQo8L3N0"
    "eWxlPgo8L2hlYWQ+Cjxib2R5PgoKPGhlYWRlciBjbGFzcz0idG9wYmFyIj4KICA8ZGl2IGNsYXNzPSJ0b3BiYXItaW5uZXIiPgog"
    "ICAgPGRpdiBjbGFzcz0iYnJhbmQiPgogICAgICA8aDE+8J+OkyBQZWRhZ29nbGFyIEF0dGVzdGF0c2l5YXNpIHZhIFNlcnRpZmlr"
    "YXQgUGxhdGZvcm1hc2k8L2gxPgogICAgICA8cD5LYXJtYW5hIHR1bWFuaSB0YSdsaW0gc2lmYXRpbmkgb3NoaXJpc2ggdGl6aW1p"
    "IOKAoiAyMDI2PC9wPgogICAgPC9kaXY+CiAgICA8ZGl2IGlkPSJ1c2VyUGlsbCIgY2xhc3M9InVzZXItcGlsbCBoaWRkZW4iPgog"
    "ICAgICA8c3BhbiBpZD0idXNlckxhYmVsIj48L3NwYW4+CiAgICAgIDxidXR0b24gb25jbGljaz0ic2hvd1JlZ01vZGFsKHRydWUp"
    "Ij5UYWhyaXJsYXNoPC9idXR0b24+CiAgICA8L2Rpdj4KICA8L2Rpdj4KPC9oZWFkZXI+Cgo8bWFpbiBjbGFzcz0iY29udGFpbmVy"
    "Ij4KICA8IS0tIFJFR0lTVFJBVElPTiBTQ1JFRU4gLS0+CiAgPHNlY3Rpb24gaWQ9InJlZ1ZpZXciIGNsYXNzPSJjYXJkIj4KICAg"
    "IDxoMiBzdHlsZT0iY29sb3I6dmFyKC0tbmF2eSk7Zm9udC1zaXplOjIwcHg7Ij5Sbyd5eGF0ZGFuIG8ndGlzaCAoTWFqYnVyaXkp"
    "PC9oMj4KICAgIDxwIHN0eWxlPSJjb2xvcjp2YXIoLS1tdXRlZCk7Zm9udC1zaXplOjEzLjVweDttYXJnaW4tdG9wOjRweDsiPgog"
    "ICAgICBBdHRlc3RhdHNpeWEgdmEgc2VydGlmaWthdCB0ZXN0bGFyaWRhbiBmb3lkYWxhbmlzaCBoYW1kYSBoYXIgYmlyIHBlZGFn"
    "b2cgdWNodW4gdGFrcm9ybGFubWFzIHRlc3QgdmFyaWFudGluaSBzaGFrbGxhbnRpcmlzaCB1Y2h1biBtYSdsdW1vdGxhcmluZ2l6"
    "bmkga2lyaXRpbmcuCiAgICA8L3A+CiAgICA8Zm9ybSBpZD0icmVnRm9ybSIgb25zdWJtaXQ9InN1Ym1pdFJlZ2lzdHJhdGlvbihl"
    "dmVudCkiPgogICAgICA8ZGl2IGNsYXNzPSJmb3JtLWdyaWQiPgogICAgICAgIDxkaXY+CiAgICAgICAgICA8bGFiZWwgZm9yPSJy"
    "ZWdOYW1lIj5GLkkuU2guICh0bydsaXEpPC9sYWJlbD4KICAgICAgICAgIDxpbnB1dCBpZD0icmVnTmFtZSIgdHlwZT0idGV4dCIg"
    "cmVxdWlyZWQgcGxhY2Vob2xkZXI9Ik1hc2FsYW46IEthcmltb3YgQXppemJlayBTaHV4cmF0b3ZpY2giIG1pbmxlbmd0aD0iNCI+"
    "CiAgICAgICAgPC9kaXY+CiAgICAgICAgPGRpdj4KICAgICAgICAgIDxsYWJlbCBmb3I9InJlZ1NjaG9vbCI+TWFrdGFiIC8gTXVh"
    "c3Nhc2EgKDHigJMzMyk8L2xhYmVsPgogICAgICAgICAgPHNlbGVjdCBpZD0icmVnU2Nob29sIiByZXF1aXJlZD48L3NlbGVjdD4K"
    "ICAgICAgICA8L2Rpdj4KICAgICAgICA8ZGl2PgogICAgICAgICAgPGxhYmVsIGZvcj0icmVnU3ViamVjdCI+QXNvc2l5IGZhbiAo"
    "MTUgdGEgZmFuKTwvbGFiZWw+CiAgICAgICAgICA8c2VsZWN0IGlkPSJyZWdTdWJqZWN0IiByZXF1aXJlZD48L3NlbGVjdD4KICAg"
    "ICAgICA8L2Rpdj4KICAgICAgICA8ZGl2PgogICAgICAgICAgPGxhYmVsIGZvcj0icmVnQ2F0ZWdvcnkiPkFtYWxkYWdpIHRvaWZh"
    "IC8gTGF2b3ppbTwvbGFiZWw+CiAgICAgICAgICA8c2VsZWN0IGlkPSJyZWdDYXRlZ29yeSI+CiAgICAgICAgICAgIDxvcHRpb24g"
    "dmFsdWU9Ik11dGF4YXNzaXMiPk11dGF4YXNzaXM8L29wdGlvbj4KICAgICAgICAgICAgPG9wdGlvbiB2YWx1ZT0iSWtraW5jaGkg"
    "dG9pZmEiPklra2luY2hpIHRvaWZhPC9vcHRpb24+CiAgICAgICAgICAgIDxvcHRpb24gdmFsdWU9IkJpcmluY2hpIHRvaWZhIj5C"
    "aXJpbmNoaSB0b2lmYTwvb3B0aW9uPgogICAgICAgICAgICA8b3B0aW9uIHZhbHVlPSJPbGl5IHRvaWZhIj5PbGl5IHRvaWZhPC9v"
    "cHRpb24+CiAgICAgICAgICA8L3NlbGVjdD4KICAgICAgICA8L2Rpdj4KICAgICAgPC9kaXY+CiAgICAgIDxkaXYgc3R5bGU9Im1h"
    "cmdpbi10b3A6MTZweDtkaXNwbGF5OmZsZXg7Z2FwOjEwcHg7ZmxleC13cmFwOndyYXA7Ij4KICAgICAgICA8YnV0dG9uIHR5cGU9"
    "InN1Ym1pdCIgY2xhc3M9ImJ0biBidG4tcHJpbWFyeSI+4pyFIFBsYXRmb3JtYWdhIGtpcmlzaDwvYnV0dG9uPgogICAgICA8L2Rp"
    "dj4KICAgIDwvZm9ybT4KICA8L3NlY3Rpb24+CgogIDwhLS0gTUFJTiBEQVNIQk9BUkQgLS0+CiAgPHNlY3Rpb24gaWQ9ImhvbWVW"
    "aWV3IiBjbGFzcz0iaGlkZGVuIj4KICAgIDxkaXYgY2xhc3M9ImNhcmQiPgogICAgICA8ZGl2IHN0eWxlPSJkaXNwbGF5OmZsZXg7"
    "ZmxleC13cmFwOndyYXA7anVzdGlmeS1jb250ZW50OnNwYWNlLWJldHdlZW47YWxpZ24taXRlbXM6Y2VudGVyO2dhcDoxMnB4OyI+"
    "CiAgICAgICAgPGRpdj4KICAgICAgICAgIDxoMiBzdHlsZT0iY29sb3I6dmFyKC0tbmF2eSk7Zm9udC1zaXplOjE5cHg7Ij5UZXN0"
    "IGJvJ2xpbWxhcmkgdmEgMjAyNi15aWwgbmF0aWphbGFyaTwvaDI+CiAgICAgICAgICA8cCBzdHlsZT0iY29sb3I6dmFyKC0tbXV0"
    "ZWQpO2ZvbnQtc2l6ZToxM3B4O21hcmdpbi10b3A6M3B4OyI+CiAgICAgICAgICAgIFRhbmxhbmdhbiBmYW46IDxzdHJvbmcgaWQ9"
    "ImFjdGl2ZVN1YmplY3RMYWJlbCI+PC9zdHJvbmc+ICZuYnNwO3wmbmJzcDsKICAgICAgICAgICAgPHNwYW4gaWQ9ImFjdGl2ZVRp"
    "bWVSdWxlIj48L3NwYW4+CiAgICAgICAgICA8L3A+CiAgICAgICAgPC9kaXY+CiAgICAgICAgPGRpdiBzdHlsZT0ibWluLXdpZHRo"
    "OjIyMHB4OyI+CiAgICAgICAgICA8bGFiZWwgZm9yPSJzdWJqZWN0U3dpdGNoZXIiIHN0eWxlPSJtYXJnaW4tYm90dG9tOjRweDsi"
    "PlRlc3QgZmFuaW5pIGFsbWFzaHRpcmlzaCAoMTUgdGEgZmFuKTo8L2xhYmVsPgogICAgICAgICAgPHNlbGVjdCBpZD0ic3ViamVj"
    "dFN3aXRjaGVyIiBvbmNoYW5nZT0iY2hhbmdlU3ViamVjdCh0aGlzLnZhbHVlKSI+PC9zZWxlY3Q+CiAgICAgICAgPC9kaXY+CiAg"
    "ICAgIDwvZGl2PgoKICAgICAgPGRpdiBjbGFzcz0iaGVyby1ncmlkIj4KICAgICAgICA8YnV0dG9uIGNsYXNzPSJtb2RlLWJ0biIg"
    "b25jbGljaz0ic3RhcnRUZXN0KCdhdHRlc3RhdGlvbicpIj4KICAgICAgICAgIDxzcGFuIGNsYXNzPSJtb2RlLWljb24iPvCfk5w8"
    "L3NwYW4+CiAgICAgICAgICA8c3BhbiBjbGFzcz0ibW9kZS10aXRsZSI+UGVkYWdvZ2xhciBhdHRlc3RhdHNpeWFzaTwvc3Bhbj4K"
    "ICAgICAgICAgIDxzcGFuIGNsYXNzPSJtb2RlLW1ldGEiPjQwIHRhIHNhdm9sICgzNSBtdXRheGFzc2lzbGlrICsgNSBrYXNiIHN0"
    "YW5kYXJ0aSkuIEhhciBiaXIgc2F2b2wgMi41IGJhbGwg4oCUIGphbWkgMTAwIGJhbGwuPC9zcGFuPgogICAgICAgICAgPHNwYW4g"
    "Y2xhc3M9Im1vZGUtdGFnIiBpZD0iYXR0VGltZVRhZyI+VmFxdDogMTIwIGRhcTwvc3Bhbj4KICAgICAgICA8L2J1dHRvbj4KCiAg"
    "ICAgICAgPGJ1dHRvbiBjbGFzcz0ibW9kZS1idG4iIG9uY2xpY2s9InN0YXJ0VGVzdCgnbWlsbGl5X3NlcnQnKSI+CiAgICAgICAg"
    "ICA8c3BhbiBjbGFzcz0ibW9kZS1pY29uIj7wn4e68J+Hvzwvc3Bhbj4KICAgICAgICAgIDxzcGFuIGNsYXNzPSJtb2RlLXRpdGxl"
    "Ij5NaWxsaXkgc2VydGlmaWthdCB0ZXN0IHNpbm92aTwvc3Bhbj4KICAgICAgICAgIDxzcGFuIGNsYXNzPSJtb2RlLW1ldGEiPjQ1"
    "IHRhIHRvcHNoaXJpcSAoMzUgeW9waXEgKyA5IG9jaGlxIGEvYiArIDEga2F0dGEgNDUtdG9wc2hpcmlxKS4gQmFyY2hhIDE1IGZh"
    "biB1Y2h1bi48L3NwYW4+CiAgICAgICAgICA8c3BhbiBjbGFzcz0ibW9kZS10YWciPlZhcXQ6IDE4MCBkYXEgKDMgc29hdCk8L3Nw"
    "YW4+CiAgICAgICAgPC9idXR0b24+CgogICAgICAgIDxidXR0b24gY2xhc3M9Im1vZGUtYnRuIiBvbmNsaWNrPSJzdGFydFRlc3Qo"
    "J3hhbHFhcm9fc2VydCcpIj4KICAgICAgICAgIDxzcGFuIGNsYXNzPSJtb2RlLWljb24iPvCfjI08L3NwYW4+CiAgICAgICAgICA8"
    "c3BhbiBjbGFzcz0ibW9kZS10aXRsZSI+WGFscWFybyBzZXJ0aWZpa2F0IHRlc3Qgc2lub3ZpPC9zcGFuPgogICAgICAgICAgPHNw"
    "YW4gY2xhc3M9Im1vZGUtbWV0YSI+NDUgdGEgdG9wc2hpcmlxICh4YWxxYXJvIGJhaG9sYXNoIG1lem9ubGFyaSBhc29zaWRhLCAz"
    "NSB5b3BpcSArIDkgb2NoaXEgKyAxIGtvbXBsZWtzKS48L3NwYW4+CiAgICAgICAgICA8c3BhbiBjbGFzcz0ibW9kZS10YWciPlZh"
    "cXQ6IDE4MCBkYXEgKDMgc29hdCk8L3NwYW4+CiAgICAgICAgPC9idXR0b24+CgogICAgICAgIDxidXR0b24gY2xhc3M9Im1vZGUt"
    "YnRuIiBvbmNsaWNrPSJzdGFydFRlc3QoJ2thc2JpeV9zZXJ0JykiPgogICAgICAgICAgPHNwYW4gY2xhc3M9Im1vZGUtaWNvbiI+"
    "8J+PhTwvc3Bhbj4KICAgICAgICAgIDxzcGFuIGNsYXNzPSJtb2RlLXRpdGxlIj5LYXNiaXkgc2VydGlmaWthdCBpbXRpaG9uaTwv"
    "c3Bhbj4KICAgICAgICAgIDxzcGFuIGNsYXNzPSJtb2RlLW1ldGEiPjUwIHRhIHNhdm9sICg0MCBtdXRheGFzc2lzbGlrIGZhbmkg"
    "KyAxMCBwZWRhZ29naWsgbWFob3JhdCkuPC9zcGFuPgogICAgICAgICAgPHNwYW4gY2xhc3M9Im1vZGUtdGFnIj5WYXF0OiA5MCBk"
    "YXEgKDEgc29hdCAzMCBkYXEpPC9zcGFuPgogICAgICAgIDwvYnV0dG9uPgoKICAgICAgICA8YnV0dG9uIGNsYXNzPSJtb2RlLWJ0"
    "biBnb2xkLWNhcmQiIG9uY2xpY2s9Im9wZW5SZXN1bHRzU2VjdGlvbigpIj4KICAgICAgICAgIDxzcGFuIGNsYXNzPSJtb2RlLWlj"
    "b24iPvCfk4o8L3NwYW4+CiAgICAgICAgICA8c3BhbiBjbGFzcz0ibW9kZS10aXRsZSI+UGVkYWdvZ2xhciBhdHRlc3RhdHNpeWFz"
    "aSBuYXRpamFsYXJpICgyMDI2KTwvc3Bhbj4KICAgICAgICAgIDxzcGFuIGNsYXNzPSJtb2RlLW1ldGEiPjIwMjYteWlsIGJhaG9y"
    "Z2kgYXR0ZXN0YXRzaXlhIGphZHZhbGksIGRpYWdyYW1tYWxhciB2YSA4NisgYmFsbCBvbGdhbiAzOCBuYWZhciBwZWRhZ29nIHJv"
    "J3l4YXRpLjwvc3Bhbj4KICAgICAgICAgIDxzcGFuIGNsYXNzPSJtb2RlLXRhZyI+MzMgbWFrdGFiIOKAoiA3NTUgaXNodGlyb2tj"
    "aGk8L3NwYW4+CiAgICAgICAgPC9idXR0b24+CiAgICAgIDwvZGl2PgoKICAgICAgPGRpdiBjbGFzcz0iY3JpdGVyaWEtZ3JpZCI+"
    "CiAgICAgICAgPGRpdiBjbGFzcz0iY3JpdGVyaWEtaXRlbSI+PHN0cm9uZz5PbGl5IHRvaWZhPC9zdHJvbmc+ODAgYmFsbCB2YSB1"
    "bmRhbiB5dXFvcmk8L2Rpdj4KICAgICAgICA8ZGl2IGNsYXNzPSJjcml0ZXJpYS1pdGVtIj48c3Ryb25nPkJpcmluY2hpIHRvaWZh"
    "PC9zdHJvbmc+NzAgYmFsbCB2YSB1bmRhbiB5dXFvcmk8L2Rpdj4KICAgICAgICA8ZGl2IGNsYXNzPSJjcml0ZXJpYS1pdGVtIj48"
    "c3Ryb25nPklra2luY2hpIHRvaWZhPC9zdHJvbmc+NjAgYmFsbCB2YSB1bmRhbiB5dXFvcmk8L2Rpdj4KICAgICAgICA8ZGl2IGNs"
    "YXNzPSJjcml0ZXJpYS1pdGVtIj48c3Ryb25nPlRha3Jvcmxhbm1hcyBiYXphPC9zdHJvbmc+SGFyIGJpciBmb3lkYWxhbnV2Y2hp"
    "Z2EgYWxvaGlkYSBzYXZvbCB0bydwbGFtaTwvZGl2PgogICAgICA8L2Rpdj4KICAgIDwvZGl2PgoKICAgIDxkaXYgY2xhc3M9Imlu"
    "Zm8tYmFubmVyIj4KICAgICAgPHN0cm9uZz5SYXNtaXkgbWEnbHVtb3Q6PC9zdHJvbmc+IFVzaGJ1IGJhaG9sYXNoIG1lem9ubGFy"
    "aSBPJ3piZWtpc3RvbiBSZXNwdWJsaWthc2kgVmF6aXJsYXIgTWFoa2FtYXNpbmluZyBwZWRhZ29nIGthZHJsYXJuaSBhdHRlc3Rh"
    "dHNpeWFkYW4gbyd0a2F6aXNoIHRhcnRpYmluaSBiZWxnaWxvdmNoaSB0ZWdpc2hsaSBxYXJvcmxhcmkgYXNvc2lkYSBzaGFrbGxh"
    "bnRpcmlsZ2FuLiBPZydpciBmYW5sYXIgKE1hdGVtYXRpa2EsIEZpemlrYSwgS2lteW8sIEluZm9ybWF0aWthKSB1Y2h1biBoYXIg"
    "YmlyIHNhdm9sZ2EgPHN0cm9uZz4zIGRhcWlxYTwvc3Ryb25nPiwgcW9sZ2FuIGZhbmxhcmdhIDxzdHJvbmc+MiBkYXFpcWE8L3N0"
    "cm9uZz4gYWpyYXRpbGFkaS4KICAgIDwvZGl2PgoKICAgIDxkaXYgaWQ9Im15SGlzdG9yeUNhcmQiIGNsYXNzPSJjYXJkIGhpZGRl"
    "biI+CiAgICAgIDxoMyBzdHlsZT0iY29sb3I6dmFyKC0tbmF2eSk7bWFyZ2luLWJvdHRvbToxMHB4OyI+TWVuaW5nIHRvcHNoaXJn"
    "YW4gdGVzdGxhcmltPC9oMz4KICAgICAgPGRpdiBjbGFzcz0idGFibGUtd3JhcCI+PHRhYmxlIGlkPSJteUhpc3RvcnlUYWJsZSI+"
    "PHRoZWFkPjx0cj48dGg+VGVzdCB0dXJpPC90aD48dGg+RmFuPC90aD48dGg+VG8nZydyaTwvdGg+PHRoPkJhbGw8L3RoPjx0aD5G"
    "b2l6PC90aD48dGg+VG9pZmEgLyBOYXRpamE8L3RoPjx0aD5TYW5hPC90aD48L3RyPjwvdGhlYWQ+PHRib2R5PjwvdGJvZHk+PC90"
    "YWJsZT48L2Rpdj4KICAgIDwvZGl2PgogIDwvc2VjdGlvbj4KCiAgPCEtLSBRVUlaIFZJRVcgLS0+CiAgPHNlY3Rpb24gaWQ9InF1"
    "aXpWaWV3IiBjbGFzcz0iY2FyZCBoaWRkZW4iPgogICAgPGRpdiBjbGFzcz0icXVpei1oZWFkZXIiPgogICAgICA8ZGl2PgogICAg"
    "ICAgIDxoMiBpZD0icXVpelRpdGxlIiBzdHlsZT0iZm9udC1zaXplOjE3cHg7Y29sb3I6dmFyKC0tbmF2eSk7Ij48L2gyPgogICAg"
    "ICAgIDxkaXYgaWQ9InF1aXpTdWIiIHN0eWxlPSJmb250LXNpemU6MTIuNXB4O2NvbG9yOnZhcigtLW11dGVkKTsiPjwvZGl2Pgog"
    "ICAgICA8L2Rpdj4KICAgICAgPGRpdiBzdHlsZT0iZGlzcGxheTpmbGV4O2FsaWduLWl0ZW1zOmNlbnRlcjtnYXA6MTBweDsiPgog"
    "ICAgICAgIDxkaXYgaWQ9InF1aXpUaW1lciIgY2xhc3M9InRpbWVyLWJveCI+MDA6MDA8L2Rpdj4KICAgICAgICA8YnV0dG9uIGNs"
    "YXNzPSJidG4gYnRuLWRhbmdlciIgb25jbGljaz0iY29uZmlybUZpbmlzaCgpIj7wn5uRIFlha3VubGFzaDwvYnV0dG9uPgogICAg"
    "ICA8L2Rpdj4KICAgIDwvZGl2PgogICAgPGRpdiBjbGFzcz0icHJvZ3Jlc3MtYmFyIj48ZGl2IGlkPSJxdWl6UHJvZ3Jlc3MiIGNs"
    "YXNzPSJwcm9ncmVzcy1maWxsIiBzdHlsZT0id2lkdGg6MCUiPjwvZGl2PjwvZGl2PgogICAgPGRpdiBpZD0icXVlc3Rpb25BcmVh"
    "Ij48L2Rpdj4KICAgIDxkaXYgY2xhc3M9ImZvb3Rlci1hY3Rpb25zIj4KICAgICAgPGJ1dHRvbiBjbGFzcz0iYnRuIGJ0bi1zZWNv"
    "bmRhcnkiIG9uY2xpY2s9Im5hdlF1ZXN0aW9uKC0xKSIgaWQ9InByZXZCdG4iPuKshe+4jyBPbGRpbmdpPC9idXR0b24+CiAgICAg"
    "IDxkaXYgc3R5bGU9ImRpc3BsYXk6ZmxleDtnYXA6OHB4OyI+CiAgICAgICAgPGJ1dHRvbiBjbGFzcz0iYnRuIGJ0bi1zZWNvbmRh"
    "cnkiIG9uY2xpY2s9Im5hdlF1ZXN0aW9uKDEpIiBpZD0ibmV4dEJ0biI+S2V5aW5naSDinqHvuI88L2J1dHRvbj4KICAgICAgICA8"
    "YnV0dG9uIGNsYXNzPSJidG4gYnRuLXN1Y2Nlc3MiIG9uY2xpY2s9ImNvbmZpcm1GaW5pc2goKSI+4pyFIFRlc3RuaSB0dWdhdGlz"
    "aDwvYnV0dG9uPgogICAgICA8L2Rpdj4KICAgIDwvZGl2PgogICAgPGRpdiBpZD0icXVlc3Rpb25QYWxldHRlIiBjbGFzcz0icGFs"
    "ZXR0ZSI+PC9kaXY+CiAgPC9zZWN0aW9uPgoKICA8IS0tIFJFU1VMVCBTVU1NQVJZIFZJRVcgLS0+CiAgPHNlY3Rpb24gaWQ9InN1"
    "bW1hcnlWaWV3IiBjbGFzcz0iY2FyZCBoaWRkZW4iPjwvc2VjdGlvbj4KCiAgPCEtLSAyMDI2IEFUVEVTVEFUSU9OIFJFU1VMVFMg"
    "VklFVyAtLT4KICA8c2VjdGlvbiBpZD0icmVzdWx0czIwMjZWaWV3IiBjbGFzcz0iaGlkZGVuIj4KICAgIDxkaXYgY2xhc3M9ImNh"
    "cmQiPgogICAgICA8ZGl2IHN0eWxlPSJkaXNwbGF5OmZsZXg7ZmxleC13cmFwOndyYXA7anVzdGlmeS1jb250ZW50OnNwYWNlLWJl"
    "dHdlZW47YWxpZ24taXRlbXM6Y2VudGVyO2dhcDoxMnB4O21hcmdpbi1ib3R0b206MTRweDsiPgogICAgICAgIDxkaXY+CiAgICAg"
    "ICAgICA8aDIgc3R5bGU9ImNvbG9yOnZhcigtLW5hdnkpO2ZvbnQtc2l6ZToxOXB4OyI+8J+TiiAyMDI2LXlpbCBiYWhvcmdpIHBl"
    "ZGFnb2dsYXIgYXR0ZXN0YXRzaXlhc2kgbmF0aWphbGFyaTwvaDI+CiAgICAgICAgICA8cCBzdHlsZT0iY29sb3I6dmFyKC0tbXV0"
    "ZWQpO2ZvbnQtc2l6ZToxMi41cHg7bWFyZ2luLXRvcDoycHg7IiBpZD0ib3JkZXJSZWZUZXh0Ij48L3A+CiAgICAgICAgPC9kaXY+"
    "CiAgICAgICAgPGJ1dHRvbiBjbGFzcz0iYnRuIGJ0bi1zZWNvbmRhcnkiIG9uY2xpY2s9ImdvSG9tZSgpIj7irIXvuI8gQm9zaCBt"
    "ZW55dWdhIHFheXRpc2g8L2J1dHRvbj4KICAgICAgPC9kaXY+CgogICAgICA8ZGl2IGNsYXNzPSJuYXYtdGFicyI+CiAgICAgICAg"
    "PGJ1dHRvbiBjbGFzcz0idGFiLWJ0biBhY3RpdmUiIGlkPSJ0YWJTcHJpbmciIG9uY2xpY2s9InN3aXRjaFJlc1RhYignc3ByaW5n"
    "JykiPvCfj6sgMeKAkzMzIE1ha3RhYmxhciAoQmFob3JnaSAyMDI2KTwvYnV0dG9uPgogICAgICAgIDxidXR0b24gY2xhc3M9InRh"
    "Yi1idG4iIGlkPSJ0YWJIaWdoIiBvbmNsaWNrPSJzd2l0Y2hSZXNUYWIoJ2hpZ2gnKSI+8J+PhiA4NisgYmFsbCBvbGdhbiBvJ3Fp"
    "dHV2Y2hpbGFyICgzOCBuYWZhcik8L2J1dHRvbj4KICAgICAgPC9kaXY+CgogICAgICA8ZGl2IGlkPSJzcHJpbmdQYW5lbCI+CiAg"
    "ICAgICAgPGRpdiBpZD0ic3ByaW5nS3BpcyIgY2xhc3M9ImtwaS1yb3ciPjwvZGl2PgogICAgICAgIDxkaXYgY2xhc3M9ImNoYXJ0"
    "LWdyaWQiPgogICAgICAgICAgPGRpdiBjbGFzcz0iY2hhcnQtYm94Ij4KICAgICAgICAgICAgPGgzPlRvaWZhbGFyIHZhIG5hdGlq"
    "YWxhciB0YXFzaW1vdGkgKDc1NSBpc2h0aXJva2NoaSk8L2gzPgogICAgICAgICAgICA8Y2FudmFzIGlkPSJkb251dENoYXJ0IiB3"
    "aWR0aD0iNDYwIiBoZWlnaHQ9IjI2MCIgc3R5bGU9IndpZHRoOjEwMCU7aGVpZ2h0OmF1dG87Ij48L2NhbnZhcz4KICAgICAgICAg"
    "IDwvZGl2PgogICAgICAgICAgPGRpdiBjbGFzcz0iY2hhcnQtYm94Ij4KICAgICAgICAgICAgPGgzPlRPUC0xMCBtYWt0YWJsYXIg"
    "KE9saXkgKyAxLXRvaWZhIG9sZ2FubGFyIGJvJ3lpY2hhKTwvaDM+CiAgICAgICAgICAgIDxjYW52YXMgaWQ9InRvcFNjaG9vbHND"
    "aGFydCIgd2lkdGg9IjQ2MCIgaGVpZ2h0PSIyNjAiIHN0eWxlPSJ3aWR0aDoxMDAlO2hlaWdodDphdXRvOyI+PC9jYW52YXM+CiAg"
    "ICAgICAgICA8L2Rpdj4KICAgICAgICA8L2Rpdj4KICAgICAgICA8ZGl2IHN0eWxlPSJkaXNwbGF5OmZsZXg7Z2FwOjEwcHg7bWFy"
    "Z2luLWJvdHRvbToxMHB4O2ZsZXgtd3JhcDp3cmFwOyI+CiAgICAgICAgICA8aW5wdXQgaWQ9InNwcmluZ1NlYXJjaCIgdHlwZT0i"
    "dGV4dCIgcGxhY2Vob2xkZXI9Ik1ha3RhYiBxaWRpcmlzaCAobWFzYWxhbjogMzMsIDItQUZDSE8nSU0pLi4uIiBzdHlsZT0ibWF4"
    "LXdpZHRoOjMwMHB4OyIgb25pbnB1dD0icmVuZGVyU3ByaW5nVGFibGUoKSI+CiAgICAgICAgPC9kaXY+CiAgICAgICAgPGRpdiBj"
    "bGFzcz0idGFibGUtd3JhcCIgc3R5bGU9Im1heC1oZWlnaHQ6NTIwcHg7b3ZlcmZsb3cteTphdXRvOyI+CiAgICAgICAgICA8dGFi"
    "bGUgaWQ9InNwcmluZ1RhYmxlIj4KICAgICAgICAgICAgPHRoZWFkPgogICAgICAgICAgICAgIDx0cj4KICAgICAgICAgICAgICAg"
    "IDx0aD7ihJY8L3RoPjx0aD5NYWt0YWI8L3RoPjx0aD5Jc2h0aXJvayBldGdhbjwvdGg+PHRoPk1hamJ1cml5PC90aD48dGg+TmF2"
    "YmF0ZGFuIHRhc2hxYXJpPC90aD4KICAgICAgICAgICAgICAgIDx0aD5PJ3RhIG9sbWFnYW48L3RoPjx0aD5PbGl5IHRvaWZhPC90"
    "aD48dGg+MS10b2lmYTwvdGg+PHRoPjItdG9pZmE8L3RoPgogICAgICAgICAgICAgICAgPHRoPk11dGF4YXNzaXMgc2FxbC48L3Ro"
    "Pjx0aD5Mb3lpcSBlbWFzPC90aD48dGg+T2xpeSBtYSdsdW1vdHNpejwvdGg+PHRoPlV6cmxpPC90aD4KICAgICAgICAgICAgICA8"
    "L3RyPgogICAgICAgICAgICA8L3RoZWFkPgogICAgICAgICAgICA8dGJvZHk+PC90Ym9keT4KICAgICAgICAgIDwvdGFibGU+CiAg"
    "ICAgICAgPC9kaXY+CiAgICAgIDwvZGl2PgoKICAgICAgPGRpdiBpZD0iaGlnaFBhbmVsIiBjbGFzcz0iaGlkZGVuIj4KICAgICAg"
    "ICA8ZGl2IGNsYXNzPSJjaGFydC1ncmlkIj4KICAgICAgICAgIDxkaXYgY2xhc3M9ImNoYXJ0LWJveCI+CiAgICAgICAgICAgIDxo"
    "Mz44NisgYmFsbCBvbGdhbiBwZWRhZ29nbGFyIOKAlCBmYW5sYXIga2VzaW1pZGE8L2gzPgogICAgICAgICAgICA8Y2FudmFzIGlk"
    "PSJoaWdoU3ViakNoYXJ0IiB3aWR0aD0iNDYwIiBoZWlnaHQ9IjI2MCIgc3R5bGU9IndpZHRoOjEwMCU7aGVpZ2h0OmF1dG87Ij48"
    "L2NhbnZhcz4KICAgICAgICAgIDwvZGl2PgogICAgICAgICAgPGRpdiBjbGFzcz0iY2hhcnQtYm94Ij4KICAgICAgICAgICAgPGgz"
    "Pjg2KyBiYWxsIG9sZ2FuIHBlZGFnb2dsYXIg4oCUIGJhbGxhciB0YXFzaW1vdGk8L2gzPgogICAgICAgICAgICA8Y2FudmFzIGlk"
    "PSJoaWdoU2NvcmVDaGFydCIgd2lkdGg9IjQ2MCIgaGVpZ2h0PSIyNjAiIHN0eWxlPSJ3aWR0aDoxMDAlO2hlaWdodDphdXRvOyI+"
    "PC9jYW52YXM+CiAgICAgICAgICA8L2Rpdj4KICAgICAgICA8L2Rpdj4KICAgICAgICA8ZGl2IHN0eWxlPSJkaXNwbGF5OmZsZXg7"
    "Z2FwOjEwcHg7bWFyZ2luLWJvdHRvbToxMHB4O2ZsZXgtd3JhcDp3cmFwOyI+CiAgICAgICAgICA8aW5wdXQgaWQ9ImhpZ2hTZWFy"
    "Y2giIHR5cGU9InRleHQiIHBsYWNlaG9sZGVyPSJGLkkuU2guLCBtYWt0YWIgeW9raSBmYW4gcWlkaXJpc2guLi4iIHN0eWxlPSJt"
    "YXgtd2lkdGg6MzIwcHg7IiBvbmlucHV0PSJyZW5kZXJIaWdoVGFibGUoKSI+CiAgICAgICAgICA8c2VsZWN0IGlkPSJoaWdoU3Vi"
    "akZpbHRlciIgc3R5bGU9Im1heC13aWR0aDoyNjBweDsiIG9uY2hhbmdlPSJyZW5kZXJIaWdoVGFibGUoKSI+PG9wdGlvbiB2YWx1"
    "ZT0iIj5CYXJjaGEgZmFubGFyPC9vcHRpb24+PC9zZWxlY3Q+CiAgICAgICAgPC9kaXY+CiAgICAgICAgPGRpdiBjbGFzcz0idGFi"
    "bGUtd3JhcCIgc3R5bGU9Im1heC1oZWlnaHQ6NTQwcHg7b3ZlcmZsb3cteTphdXRvOyI+CiAgICAgICAgICA8dGFibGUgaWQ9Imhp"
    "Z2hUYWJsZSI+CiAgICAgICAgICAgIDx0aGVhZD4KICAgICAgICAgICAgICA8dHI+CiAgICAgICAgICAgICAgICA8dGg+VC9SPC90"
    "aD48dGg+Ri5JLlNoLjwvdGg+PHRoPk11YXNzYXNhPC90aD48dGg+RmFuPC90aD48dGg+QmFsbDwvdGg+CiAgICAgICAgICAgICAg"
    "ICA8dGg+VG9pZmE8L3RoPjx0aD5TZXJ0aWZpa2F0PC90aD48dGg+RGF2cjwvdGg+CiAgICAgICAgICAgICAgPC90cj4KICAgICAg"
    "ICAgICAgPC90aGVhZD4KICAgICAgICAgICAgPHRib2R5PjwvdGJvZHk+CiAgICAgICAgICA8L3RhYmxlPgogICAgICAgIDwvZGl2"
    "PgogICAgICA8L2Rpdj4KICAgIDwvZGl2PgogIDwvc2VjdGlvbj4KPC9tYWluPgoKPHNjcmlwdD4KY29uc3QgRU1CRURERURfQVRU"
    "RVNUQVRJT04gPSB7InRpdGxlIjogIkthcm1hbmEgdHVtYW5pIDIwMjYteWlsIGJhaG9yZ2kgcGVkYWdvZ2xhciBhdHRlc3RhdHNp"
    "eWFzaSBuYXRpamFsYXJpIiwgIm9yZGVyX3JlZiI6ICJPJ3piZWtpc3RvbiBSZXNwdWJsaWthc2kgTWFrdGFiZ2FjaGEgdmEgbWFr"
    "dGFiIHRhJ2xpbWkgdmF6aXJsaWdpbmluZyAyMDI2LXlpbCAxNi1peXVuZGFnaSAyMTMtc29uIGJ1eXJ1ZydpZ2EgMTEtSUxPVkEi"
    "LCAidG90YWxzIjogeyJwYXJ0aWNpcGFudHMiOiA3NTUsICJtYW5kYXRvcnkiOiA4NSwgImV4dHJhb3JkaW5hcnkiOiA2NzAsICJl"
    "eHRyYV9mYWlsZWQiOiAzNTAsICJvbGl5IjogNzksICJiaXJpbmNoaSI6IDEyOSwgImlra2luY2hpIjogMTQ5LCAibXV0YXhhc3Np"
    "cyI6IDM0LCAibm90X2ZpdCI6IDExLCAibm9fZGVncmVlX25vdF9maXQiOiA1LCAiZXhjdXNlZF9hYnNlbnQiOiAxOH0sICJzY2hv"
    "b2xzIjogW3sibnVtIjogMSwgInNjaG9vbCI6ICIxLW1ha3RhYiIsICJyYXdfbmFtZSI6ICIxLdC80LDQutGC0LDQsSIsICJwYXJ0"
    "aWNpcGFudHMiOiAyMiwgIm1hbmRhdG9yeSI6IDQsICJleHRyYW9yZGluYXJ5IjogMTgsICJleHRyYV9mYWlsZWQiOiAxMiwgIm9s"
    "aXkiOiAxLCAiYmlyaW5jaGkiOiAwLCAiaWtraW5jaGkiOiA2LCAibXV0YXhhc3NpcyI6IDMsICJub3RfZml0IjogMCwgIm5vX2Rl"
    "Z3JlZV9ub3RfZml0IjogMCwgImV4Y3VzZWRfYWJzZW50IjogMH0sIHsibnVtIjogMiwgInNjaG9vbCI6ICIyLUFGQ0hPJ0lNIiwg"
    "InJhd19uYW1lIjogIjIt0JDQpNCn0I7QmNCcIiwgInBhcnRpY2lwYW50cyI6IDQ3LCAibWFuZGF0b3J5IjogNCwgImV4dHJhb3Jk"
    "aW5hcnkiOiA0MywgImV4dHJhX2ZhaWxlZCI6IDIzLCAib2xpeSI6IDYsICJiaXJpbmNoaSI6IDYsICJpa2tpbmNoaSI6IDExLCAi"
    "bXV0YXhhc3NpcyI6IDAsICJub3RfZml0IjogMSwgIm5vX2RlZ3JlZV9ub3RfZml0IjogMCwgImV4Y3VzZWRfYWJzZW50IjogM30s"
    "IHsibnVtIjogMywgInNjaG9vbCI6ICIzLW1ha3RhYiIsICJyYXdfbmFtZSI6ICIzLdC80LDQutGC0LDQsSIsICJwYXJ0aWNpcGFu"
    "dHMiOiAzMywgIm1hbmRhdG9yeSI6IDEsICJleHRyYW9yZGluYXJ5IjogMzIsICJleHRyYV9mYWlsZWQiOiAxNywgIm9saXkiOiAy"
    "LCAiYmlyaW5jaGkiOiAzLCAiaWtraW5jaGkiOiA3LCAibXV0YXhhc3NpcyI6IDAsICJub3RfZml0IjogMCwgIm5vX2RlZ3JlZV9u"
    "b3RfZml0IjogMCwgImV4Y3VzZWRfYWJzZW50IjogMX0sIHsibnVtIjogNCwgInNjaG9vbCI6ICI0LW1ha3RhYiIsICJyYXdfbmFt"
    "ZSI6ICI0LdC80LDQutGC0LDQsSIsICJwYXJ0aWNpcGFudHMiOiAzMCwgIm1hbmRhdG9yeSI6IDUsICJleHRyYW9yZGluYXJ5Ijog"
    "MjUsICJleHRyYV9mYWlsZWQiOiAxMiwgIm9saXkiOiA5LCAiYmlyaW5jaGkiOiAzLCAiaWtraW5jaGkiOiA0LCAibXV0YXhhc3Np"
    "cyI6IDAsICJub3RfZml0IjogMiwgIm5vX2RlZ3JlZV9ub3RfZml0IjogMCwgImV4Y3VzZWRfYWJzZW50IjogMn0sIHsibnVtIjog"
    "NSwgInNjaG9vbCI6ICI1LW1ha3RhYiIsICJyYXdfbmFtZSI6ICI1LdC80LDQutGC0LDQsSIsICJwYXJ0aWNpcGFudHMiOiAzNCwg"
    "Im1hbmRhdG9yeSI6IDQsICJleHRyYW9yZGluYXJ5IjogMzAsICJleHRyYV9mYWlsZWQiOiAxNiwgIm9saXkiOiAxLCAiYmlyaW5j"
    "aGkiOiA3LCAiaWtraW5jaGkiOiA5LCAibXV0YXhhc3NpcyI6IDEsICJub3RfZml0IjogMSwgIm5vX2RlZ3JlZV9ub3RfZml0Ijog"
    "MCwgImV4Y3VzZWRfYWJzZW50IjogMX0sIHsibnVtIjogNiwgInNjaG9vbCI6ICI2LW1ha3RhYiIsICJyYXdfbmFtZSI6ICI2LSDQ"
    "vNCw0LrRgtCw0LEiLCAicGFydGljaXBhbnRzIjogMjgsICJtYW5kYXRvcnkiOiAxLCAiZXh0cmFvcmRpbmFyeSI6IDI3LCAiZXh0"
    "cmFfZmFpbGVkIjogMTcsICJvbGl5IjogMiwgImJpcmluY2hpIjogNSwgImlra2luY2hpIjogNywgIm11dGF4YXNzaXMiOiAxLCAi"
    "bm90X2ZpdCI6IDAsICJub19kZWdyZWVfbm90X2ZpdCI6IDAsICJleGN1c2VkX2Fic2VudCI6IDB9LCB7Im51bSI6IDcsICJzY2hv"
    "b2wiOiAiNy1tYWt0YWIiLCAicmF3X25hbWUiOiAiNy3QvNCw0LrRgtCw0LEiLCAicGFydGljaXBhbnRzIjogMjQsICJtYW5kYXRv"
    "cnkiOiA0LCAiZXh0cmFvcmRpbmFyeSI6IDIwLCAiZXh0cmFfZmFpbGVkIjogMTEsICJvbGl5IjogNSwgImJpcmluY2hpIjogMywg"
    "Imlra2luY2hpIjogNiwgIm11dGF4YXNzaXMiOiAwLCAibm90X2ZpdCI6IDAsICJub19kZWdyZWVfbm90X2ZpdCI6IDAsICJleGN1"
    "c2VkX2Fic2VudCI6IDJ9LCB7Im51bSI6IDgsICJzY2hvb2wiOiAiOC1tYWt0YWIiLCAicmF3X25hbWUiOiAiOC3QvNCw0LrRgtCw"
    "0LEiLCAicGFydGljaXBhbnRzIjogMzUsICJtYW5kYXRvcnkiOiA2LCAiZXh0cmFvcmRpbmFyeSI6IDI5LCAiZXh0cmFfZmFpbGVk"
    "IjogMTUsICJvbGl5IjogNSwgImJpcmluY2hpIjogNiwgImlra2luY2hpIjogOCwgIm11dGF4YXNzaXMiOiAwLCAibm90X2ZpdCI6"
    "IDEsICJub19kZWdyZWVfbm90X2ZpdCI6IDAsICJleGN1c2VkX2Fic2VudCI6IDF9LCB7Im51bSI6IDksICJzY2hvb2wiOiAiOS1t"
    "YWt0YWIiLCAicmF3X25hbWUiOiAiOS3QvNCw0LrRgtCw0LEiLCAicGFydGljaXBhbnRzIjogMTQsICJtYW5kYXRvcnkiOiA2LCAi"
    "ZXh0cmFvcmRpbmFyeSI6IDgsICJleHRyYV9mYWlsZWQiOiAyLCAib2xpeSI6IDEsICJiaXJpbmNoaSI6IDMsICJpa2tpbmNoaSI6"
    "IDUsICJtdXRheGFzc2lzIjogMywgIm5vdF9maXQiOiAwLCAibm9fZGVncmVlX25vdF9maXQiOiAwLCAiZXhjdXNlZF9hYnNlbnQi"
    "OiAxfSwgeyJudW0iOiAxMCwgInNjaG9vbCI6ICIxMC1tYWt0YWIiLCAicmF3X25hbWUiOiAiMTAt0LzQsNC60YLQsNCxIiwgInBh"
    "cnRpY2lwYW50cyI6IDM2LCAibWFuZGF0b3J5IjogNSwgImV4dHJhb3JkaW5hcnkiOiAzMSwgImV4dHJhX2ZhaWxlZCI6IDE5LCAi"
    "b2xpeSI6IDIsICJiaXJpbmNoaSI6IDYsICJpa2tpbmNoaSI6IDcsICJtdXRheGFzc2lzIjogMSwgIm5vdF9maXQiOiAxLCAibm9f"
    "ZGVncmVlX25vdF9maXQiOiAwLCAiZXhjdXNlZF9hYnNlbnQiOiAwfSwgeyJudW0iOiAxMSwgInNjaG9vbCI6ICIxMS1tYWt0YWIi"
    "LCAicmF3X25hbWUiOiAiMTEt0LzQsNC60YLQsNCxIiwgInBhcnRpY2lwYW50cyI6IDI5LCAibWFuZGF0b3J5IjogMCwgImV4dHJh"
    "b3JkaW5hcnkiOiAyOSwgImV4dHJhX2ZhaWxlZCI6IDE4LCAib2xpeSI6IDIsICJiaXJpbmNoaSI6IDMsICJpa2tpbmNoaSI6IDQs"
    "ICJtdXRheGFzc2lzIjogMiwgIm5vdF9maXQiOiAwLCAibm9fZGVncmVlX25vdF9maXQiOiAwLCAiZXhjdXNlZF9hYnNlbnQiOiAw"
    "fSwgeyJudW0iOiAxMiwgInNjaG9vbCI6ICIxMi1tYWt0YWIiLCAicmF3X25hbWUiOiAiMTIt0LzQsNC60YLQsNCxIiwgInBhcnRp"
    "Y2lwYW50cyI6IDIwLCAibWFuZGF0b3J5IjogMywgImV4dHJhb3JkaW5hcnkiOiAxNywgImV4dHJhX2ZhaWxlZCI6IDE0LCAib2xp"
    "eSI6IDIsICJiaXJpbmNoaSI6IDIsICJpa2tpbmNoaSI6IDEsICJtdXRheGFzc2lzIjogMSwgIm5vdF9maXQiOiAwLCAibm9fZGVn"
    "cmVlX25vdF9maXQiOiAwLCAiZXhjdXNlZF9hYnNlbnQiOiAwfSwgeyJudW0iOiAxMywgInNjaG9vbCI6ICIxMy1tYWt0YWIiLCAi"
    "cmF3X25hbWUiOiAiMTMt0LzQsNC60YLQsNCxIiwgInBhcnRpY2lwYW50cyI6IDI3LCAibWFuZGF0b3J5IjogNSwgImV4dHJhb3Jk"
    "aW5hcnkiOiAyMiwgImV4dHJhX2ZhaWxlZCI6IDE3LCAib2xpeSI6IDEsICJiaXJpbmNoaSI6IDMsICJpa2tpbmNoaSI6IDIsICJt"
    "dXRheGFzc2lzIjogMiwgIm5vdF9maXQiOiAwLCAibm9fZGVncmVlX25vdF9maXQiOiAyLCAiZXhjdXNlZF9hYnNlbnQiOiAwfSwg"
    "eyJudW0iOiAxNCwgInNjaG9vbCI6ICIxNC1tYWt0YWIiLCAicmF3X25hbWUiOiAiMTQt0LzQsNC60YLQsNCxIiwgInBhcnRpY2lw"
    "YW50cyI6IDIxLCAibWFuZGF0b3J5IjogNiwgImV4dHJhb3JkaW5hcnkiOiAxNSwgImV4dHJhX2ZhaWxlZCI6IDgsICJvbGl5Ijog"
    "MSwgImJpcmluY2hpIjogMiwgImlra2luY2hpIjogMiwgIm11dGF4YXNzaXMiOiAyLCAibm90X2ZpdCI6IDEsICJub19kZWdyZWVf"
    "bm90X2ZpdCI6IDMsICJleGN1c2VkX2Fic2VudCI6IDB9LCB7Im51bSI6IDE1LCAic2Nob29sIjogIjE1LW1ha3RhYiIsICJyYXdf"
    "bmFtZSI6ICIxNS3QvNCw0LrRgtCw0LEiLCAicGFydGljaXBhbnRzIjogMTgsICJtYW5kYXRvcnkiOiAxLCAiZXh0cmFvcmRpbmFy"
    "eSI6IDE3LCAiZXh0cmFfZmFpbGVkIjogNSwgIm9saXkiOiAyLCAiYmlyaW5jaGkiOiA0LCAiaWtraW5jaGkiOiA2LCAibXV0YXhh"
    "c3NpcyI6IDEsICJub3RfZml0IjogMCwgIm5vX2RlZ3JlZV9ub3RfZml0IjogMCwgImV4Y3VzZWRfYWJzZW50IjogMH0sIHsibnVt"
    "IjogMTYsICJzY2hvb2wiOiAiMTYtbWFrdGFiIiwgInJhd19uYW1lIjogIjE2LdC80LDQutGC0LDQsSIsICJwYXJ0aWNpcGFudHMi"
    "OiA5LCAibWFuZGF0b3J5IjogMSwgImV4dHJhb3JkaW5hcnkiOiA4LCAiZXh0cmFfZmFpbGVkIjogMywgIm9saXkiOiAzLCAiYmly"
    "aW5jaGkiOiAyLCAiaWtraW5jaGkiOiAwLCAibXV0YXhhc3NpcyI6IDEsICJub3RfZml0IjogMCwgIm5vX2RlZ3JlZV9ub3RfZml0"
    "IjogMCwgImV4Y3VzZWRfYWJzZW50IjogMH0sIHsibnVtIjogMTcsICJzY2hvb2wiOiAiMTctbWFrdGFiIiwgInJhd19uYW1lIjog"
    "IjE3LdC80LDQutGC0LDQsSIsICJwYXJ0aWNpcGFudHMiOiAyOSwgIm1hbmRhdG9yeSI6IDMsICJleHRyYW9yZGluYXJ5IjogMjYs"
    "ICJleHRyYV9mYWlsZWQiOiAxNCwgIm9saXkiOiAxLCAiYmlyaW5jaGkiOiA1LCAiaWtraW5jaGkiOiA4LCAibXV0YXhhc3NpcyI6"
    "IDEsICJub3RfZml0IjogMCwgIm5vX2RlZ3JlZV9ub3RfZml0IjogMCwgImV4Y3VzZWRfYWJzZW50IjogMH0sIHsibnVtIjogMTgs"
    "ICJzY2hvb2wiOiAiMTgtbWFrdGFiIiwgInJhd19uYW1lIjogIjE4LdC80LDQutGC0LDQsSIsICJwYXJ0aWNpcGFudHMiOiAyMCwg"
    "Im1hbmRhdG9yeSI6IDMsICJleHRyYW9yZGluYXJ5IjogMTcsICJleHRyYV9mYWlsZWQiOiA3LCAib2xpeSI6IDAsICJiaXJpbmNo"
    "aSI6IDcsICJpa2tpbmNoaSI6IDMsICJtdXRheGFzc2lzIjogMywgIm5vdF9maXQiOiAwLCAibm9fZGVncmVlX25vdF9maXQiOiAw"
    "LCAiZXhjdXNlZF9hYnNlbnQiOiAwfSwgeyJudW0iOiAxOSwgInNjaG9vbCI6ICIxOS1tYWt0YWIiLCAicmF3X25hbWUiOiAiMTkt"
    "0LzQsNC60YLQsNCxIiwgInBhcnRpY2lwYW50cyI6IDIwLCAibWFuZGF0b3J5IjogMiwgImV4dHJhb3JkaW5hcnkiOiAxOCwgImV4"
    "dHJhX2ZhaWxlZCI6IDEwLCAib2xpeSI6IDIsICJiaXJpbmNoaSI6IDMsICJpa2tpbmNoaSI6IDQsICJtdXRheGFzc2lzIjogMCwg"
    "Im5vdF9maXQiOiAxLCAibm9fZGVncmVlX25vdF9maXQiOiAwLCAiZXhjdXNlZF9hYnNlbnQiOiAxfSwgeyJudW0iOiAyMCwgInNj"
    "aG9vbCI6ICIyMC1tYWt0YWIiLCAicmF3X25hbWUiOiAiMjAt0LzQsNC60YLQsNCxIiwgInBhcnRpY2lwYW50cyI6IDEyLCAibWFu"
    "ZGF0b3J5IjogMiwgImV4dHJhb3JkaW5hcnkiOiAxMCwgImV4dHJhX2ZhaWxlZCI6IDcsICJvbGl5IjogMSwgImJpcmluY2hpIjog"
    "MCwgImlra2luY2hpIjogMywgIm11dGF4YXNzaXMiOiAwLCAibm90X2ZpdCI6IDEsICJub19kZWdyZWVfbm90X2ZpdCI6IDAsICJl"
    "eGN1c2VkX2Fic2VudCI6IDB9LCB7Im51bSI6IDIxLCAic2Nob29sIjogIjIxLW1ha3RhYiIsICJyYXdfbmFtZSI6ICIyMS3QvNCw"
    "0LrRgtCw0LEiLCAicGFydGljaXBhbnRzIjogMzYsICJtYW5kYXRvcnkiOiA0LCAiZXh0cmFvcmRpbmFyeSI6IDMyLCAiZXh0cmFf"
    "ZmFpbGVkIjogMjEsICJvbGl5IjogNSwgImJpcmluY2hpIjogNSwgImlra2luY2hpIjogMywgIm11dGF4YXNzaXMiOiAyLCAibm90"
    "X2ZpdCI6IDEsICJub19kZWdyZWVfbm90X2ZpdCI6IDAsICJleGN1c2VkX2Fic2VudCI6IDF9LCB7Im51bSI6IDIyLCAic2Nob29s"
    "IjogIjIyLW1ha3RhYiIsICJyYXdfbmFtZSI6ICIyMi3QvNCw0LrRgtCw0LEiLCAicGFydGljaXBhbnRzIjogMjAsICJtYW5kYXRv"
    "cnkiOiAzLCAiZXh0cmFvcmRpbmFyeSI6IDE3LCAiZXh0cmFfZmFpbGVkIjogOSwgIm9saXkiOiAyLCAiYmlyaW5jaGkiOiAzLCAi"
    "aWtraW5jaGkiOiA2LCAibXV0YXhhc3NpcyI6IDAsICJub3RfZml0IjogMCwgIm5vX2RlZ3JlZV9ub3RfZml0IjogMCwgImV4Y3Vz"
    "ZWRfYWJzZW50IjogMX0sIHsibnVtIjogMjMsICJzY2hvb2wiOiAiMjMtbWFrdGFiIiwgInJhd19uYW1lIjogIjIzLdC80LDQutGC"
    "0LDQsSIsICJwYXJ0aWNpcGFudHMiOiA0LCAibWFuZGF0b3J5IjogMiwgImV4dHJhb3JkaW5hcnkiOiAyLCAiZXh0cmFfZmFpbGVk"
    "IjogMSwgIm9saXkiOiAxLCAiYmlyaW5jaGkiOiAxLCAiaWtraW5jaGkiOiAxLCAibXV0YXhhc3NpcyI6IDEsICJub3RfZml0Ijog"
    "MCwgIm5vX2RlZ3JlZV9ub3RfZml0IjogMCwgImV4Y3VzZWRfYWJzZW50IjogMH0sIHsibnVtIjogMjQsICJzY2hvb2wiOiAiMjQt"
    "bWFrdGFiIiwgInJhd19uYW1lIjogIjI0LdC80LDQutGC0LDQsSIsICJwYXJ0aWNpcGFudHMiOiA1LCAibWFuZGF0b3J5IjogMSwg"
    "ImV4dHJhb3JkaW5hcnkiOiA0LCAiZXh0cmFfZmFpbGVkIjogMiwgIm9saXkiOiAwLCAiYmlyaW5jaGkiOiAxLCAiaWtraW5jaGki"
    "OiAyLCAibXV0YXhhc3NpcyI6IDAsICJub3RfZml0IjogMCwgIm5vX2RlZ3JlZV9ub3RfZml0IjogMCwgImV4Y3VzZWRfYWJzZW50"
    "IjogMH0sIHsibnVtIjogMjUsICJzY2hvb2wiOiAiMjUtbWFrdGFiIiwgInJhd19uYW1lIjogIjI1LdC80LDQutGC0LDQsSIsICJw"
    "YXJ0aWNpcGFudHMiOiAxMCwgIm1hbmRhdG9yeSI6IDEsICJleHRyYW9yZGluYXJ5IjogOSwgImV4dHJhX2ZhaWxlZCI6IDMsICJv"
    "bGl5IjogMSwgImJpcmluY2hpIjogMywgImlra2luY2hpIjogMywgIm11dGF4YXNzaXMiOiAwLCAibm90X2ZpdCI6IDAsICJub19k"
    "ZWdyZWVfbm90X2ZpdCI6IDAsICJleGN1c2VkX2Fic2VudCI6IDB9LCB7Im51bSI6IDI2LCAic2Nob29sIjogIjI2LW1ha3RhYiIs"
    "ICJyYXdfbmFtZSI6ICIyNi3QvNCw0LrRgtCw0LEiLCAicGFydGljaXBhbnRzIjogNiwgIm1hbmRhdG9yeSI6IDEsICJleHRyYW9y"
    "ZGluYXJ5IjogNSwgImV4dHJhX2ZhaWxlZCI6IDMsICJvbGl5IjogMCwgImJpcmluY2hpIjogMSwgImlra2luY2hpIjogMSwgIm11"
    "dGF4YXNzaXMiOiAxLCAibm90X2ZpdCI6IDAsICJub19kZWdyZWVfbm90X2ZpdCI6IDAsICJleGN1c2VkX2Fic2VudCI6IDB9LCB7"
    "Im51bSI6IDI3LCAic2Nob29sIjogIjI3LW1ha3RhYiIsICJyYXdfbmFtZSI6ICIyNy3QvNCw0LrRgtCw0LEiLCAicGFydGljaXBh"
    "bnRzIjogMTYsICJtYW5kYXRvcnkiOiAwLCAiZXh0cmFvcmRpbmFyeSI6IDE2LCAiZXh0cmFfZmFpbGVkIjogOCwgIm9saXkiOiAy"
    "LCAiYmlyaW5jaGkiOiAxLCAiaWtraW5jaGkiOiAzLCAibXV0YXhhc3NpcyI6IDIsICJub3RfZml0IjogMCwgIm5vX2RlZ3JlZV9u"
    "b3RfZml0IjogMCwgImV4Y3VzZWRfYWJzZW50IjogMX0sIHsibnVtIjogMjgsICJzY2hvb2wiOiAiMjgtbWFrdGFiIiwgInJhd19u"
    "YW1lIjogIjI4LdC80LDQutGC0LDQsSIsICJwYXJ0aWNpcGFudHMiOiAyNiwgIm1hbmRhdG9yeSI6IDEsICJleHRyYW9yZGluYXJ5"
    "IjogMjUsICJleHRyYV9mYWlsZWQiOiAxMywgIm9saXkiOiAyLCAiYmlyaW5jaGkiOiA0LCAiaWtraW5jaGkiOiA2LCAibXV0YXhh"
    "c3NpcyI6IDEsICJub3RfZml0IjogMCwgIm5vX2RlZ3JlZV9ub3RfZml0IjogMCwgImV4Y3VzZWRfYWJzZW50IjogMX0sIHsibnVt"
    "IjogMjksICJzY2hvb2wiOiAiMjktbWFrdGFiIiwgInJhd19uYW1lIjogIjI5LdC80LDQutGC0LDQsSIsICJwYXJ0aWNpcGFudHMi"
    "OiAxMCwgIm1hbmRhdG9yeSI6IDEsICJleHRyYW9yZGluYXJ5IjogOSwgImV4dHJhX2ZhaWxlZCI6IDMsICJvbGl5IjogMiwgImJp"
    "cmluY2hpIjogMywgImlra2luY2hpIjogMSwgIm11dGF4YXNzaXMiOiAxLCAibm90X2ZpdCI6IDAsICJub19kZWdyZWVfbm90X2Zp"
    "dCI6IDAsICJleGN1c2VkX2Fic2VudCI6IDB9LCB7Im51bSI6IDMwLCAic2Nob29sIjogIjMwLW1ha3RhYiIsICJyYXdfbmFtZSI6"
    "ICIzMC1tYWt0YWIiLCAicGFydGljaXBhbnRzIjogMjksICJtYW5kYXRvcnkiOiAxLCAiZXh0cmFvcmRpbmFyeSI6IDI4LCAiZXh0"
    "cmFfZmFpbGVkIjogMTEsICJvbGl5IjogMywgImJpcmluY2hpIjogOCwgImlra2luY2hpIjogNiwgIm11dGF4YXNzaXMiOiAxLCAi"
    "bm90X2ZpdCI6IDAsICJub19kZWdyZWVfbm90X2ZpdCI6IDAsICJleGN1c2VkX2Fic2VudCI6IDF9LCB7Im51bSI6IDMxLCAic2No"
    "b29sIjogIjMxLW1ha3RhYiIsICJyYXdfbmFtZSI6ICIzMS3QvNCw0LrRgtCw0LEiLCAicGFydGljaXBhbnRzIjogMTcsICJtYW5k"
    "YXRvcnkiOiAyLCAiZXh0cmFvcmRpbmFyeSI6IDE1LCAiZXh0cmFfZmFpbGVkIjogOCwgIm9saXkiOiAyLCAiYmlyaW5jaGkiOiA0"
    "LCAiaWtraW5jaGkiOiAxLCAibXV0YXhhc3NpcyI6IDEsICJub3RfZml0IjogMSwgIm5vX2RlZ3JlZV9ub3RfZml0IjogMCwgImV4"
    "Y3VzZWRfYWJzZW50IjogMX0sIHsibnVtIjogMzIsICJzY2hvb2wiOiAiMzItbWFrdGFiIiwgInJhd19uYW1lIjogIjMyLdC80LDQ"
    "utGC0LDQsSIsICJwYXJ0aWNpcGFudHMiOiAxNywgIm1hbmRhdG9yeSI6IDAsICJleHRyYW9yZGluYXJ5IjogMTcsICJleHRyYV9m"
    "YWlsZWQiOiA0LCAib2xpeSI6IDUsICJiaXJpbmNoaSI6IDMsICJpa2tpbmNoaSI6IDUsICJtdXRheGFzc2lzIjogMCwgIm5vdF9m"
    "aXQiOiAwLCAibm9fZGVncmVlX25vdF9maXQiOiAwLCAiZXhjdXNlZF9hYnNlbnQiOiAwfSwgeyJudW0iOiAzMywgInNjaG9vbCI6"
    "ICIzMy1tYWt0YWIiLCAicmF3X25hbWUiOiAiMzMtINC80LDQutGC0LDQsSIsICJwYXJ0aWNpcGFudHMiOiA1MSwgIm1hbmRhdG9y"
    "eSI6IDIsICJleHRyYW9yZGluYXJ5IjogNDksICJleHRyYV9mYWlsZWQiOiAxNywgIm9saXkiOiA1LCAiYmlyaW5jaGkiOiAxOSwg"
    "Imlra2luY2hpIjogOCwgIm11dGF4YXNzaXMiOiAyLCAibm90X2ZpdCI6IDAsICJub19kZWdyZWVfbm90X2ZpdCI6IDAsICJleGN1"
    "c2VkX2Fic2VudCI6IDB9XSwgImhpZ2hfc2NvcmVycyI6IFt7Im51bSI6IDEsICJyZWdpb24iOiAiTmF2b2l5IHZpbG95YXRpIiwg"
    "ImRpc3RyaWN0IjogIkthcm1hbmEgdHVtYW5pIiwgInNjaG9vbCI6ICIyMSAtIHNvbmxpIHVtdW10YeKAmGxpbSBtYWt0YWJpIiwg"
    "ImFwcF9pZCI6ICJBLTEyODQ0NzYiLCAiZnVsbF9uYW1lIjogIk1PSExBUk9ZSU0gQkFIUk9NT1ZBIE9UQUJFSyBRSVpJIiwgInN1"
    "YmplY3QiOiAiQm9zaGxhbmfigJhpY2ggdGHigJhsaW0iLCAic2NvcmUiOiA4NiwgImNhdGVnb3J5IjogIk9saXkgdG9pZmEiLCAi"
    "Y2VydF9zZXJpZXMiOiAiTU1UVi1QQS1PIiwgImNlcnRfbnVtYmVyIjogIjAwNDUwNjMiLCAieWVhciI6IDIwMjYsICJwZXJpb2Qi"
    "OiAiWWFudmFyLWl5dW4ifSwgeyJudW0iOiAyLCAicmVnaW9uIjogIk5hdm9peSB2aWxveWF0aSIsICJkaXN0cmljdCI6ICJLYXJt"
    "YW5hIHR1bWFuaSIsICJzY2hvb2wiOiAiMzItc29ubGkgdW11bWl5IG8ncnRhIHRhJ2xpbSBtYWt0YWJpIiwgImFwcF9pZCI6ICJB"
    "LTEyODMwMTIiLCAiZnVsbF9uYW1lIjogIlVNSURBIEfigJhBWUJVTExPWUVWQSBBSE1BVE9WTkEiLCAic3ViamVjdCI6ICJPbmEg"
    "dGlsaSB2YSBhZGFiaXlvdCAob8q7emJlayBzaW5mbGFyIHVjaHVuKSIsICJzY29yZSI6IDg4LCAiY2F0ZWdvcnkiOiAiT2xpeSB0"
    "b2lmYSIsICJjZXJ0X3NlcmllcyI6ICJNTVRWLVBBLU8iLCAiY2VydF9udW1iZXIiOiAiMDA0NDkxMSIsICJ5ZWFyIjogMjAyNiwg"
    "InBlcmlvZCI6ICJZYW52YXItaXl1biJ9LCB7Im51bSI6IDMsICJyZWdpb24iOiAiTmF2b2l5IHZpbG95YXRpIiwgImRpc3RyaWN0"
    "IjogIkthcm1hbmEgdHVtYW5pIiwgInNjaG9vbCI6ICIzMiAtIHNvbmxpIHVtdW10YeKAmGxpbSBtYWt0YWJpIiwgImFwcF9pZCI6"
    "ICJBLTEyODE0NjMiLCAiZnVsbF9uYW1lIjogIklST0RBIEZBWFJJWUVWQSBGQVNMSURESU4gUUlaSSIsICJzdWJqZWN0IjogIk9u"
    "YSB0aWxpIHZhIGFkYWJpeW90IChvyrt6YmVrIHNpbmZsYXIgdWNodW4pIiwgInNjb3JlIjogOTYsICJjYXRlZ29yeSI6ICJPbGl5"
    "IHRvaWZhIiwgImNlcnRfc2VyaWVzIjogIk1NVFYtUEEtTyIsICJjZXJ0X251bWJlciI6ICIwMDQ0NzcwIiwgInllYXIiOiAyMDI2"
    "LCAicGVyaW9kIjogIllhbnZhci1peXVuIn0sIHsibnVtIjogNCwgInJlZ2lvbiI6ICJOYXZvaXkgdmlsb3lhdGkiLCAiZGlzdHJp"
    "Y3QiOiAiS2FybWFuYSB0dW1hbmkiLCAic2Nob29sIjogIjMwIC0gc29ubGkgdW11bXRh4oCYbGltIG1ha3RhYmkiLCAiYXBwX2lk"
    "IjogIkEtMTI5NDE1MSIsICJmdWxsX25hbWUiOiAiTE9CQVIgTUFNQVJBWElNT1ZBIEpBTU9MSURESU5PVk5BIiwgInN1YmplY3Qi"
    "OiAiSmlzbW9uaXkgdGFyYml5YSAoVW11bXRhJ2xpbSkiLCAic2NvcmUiOiA4OCwgImNhdGVnb3J5IjogIk9saXkgdG9pZmEiLCAi"
    "Y2VydF9zZXJpZXMiOiAiTU1UVi1QQS1PIiwgImNlcnRfbnVtYmVyIjogIjAwNDU5NTMiLCAieWVhciI6IDIwMjYsICJwZXJpb2Qi"
    "OiAiWWFudmFyLWl5dW4ifSwgeyJudW0iOiA1LCAicmVnaW9uIjogIk5hdm9peSB2aWxveWF0aSIsICJkaXN0cmljdCI6ICJLYXJt"
    "YW5hIHR1bWFuaSIsICJzY2hvb2wiOiAiNyAtIHNvbmxpIHVtdW10YeKAmGxpbSBtYWt0YWJpIiwgImFwcF9pZCI6ICJBLTEyOTY1"
    "NzciLCAiZnVsbF9uYW1lIjogIkpBTVNISUQgSVpaQVRVTExBWUVWIFNIVVhSQVQgT+KAmEfigJhMSSIsICJzdWJqZWN0IjogIk1h"
    "dGVtYXRpa2EiLCAic2NvcmUiOiA5MiwgImNhdGVnb3J5IjogIk9saXkgdG9pZmEiLCAiY2VydF9zZXJpZXMiOiAiTU1UVi1QQS1P"
    "IiwgImNlcnRfbnVtYmVyIjogIjAwNDYxNTQiLCAieWVhciI6IDIwMjYsICJwZXJpb2QiOiAiWWFudmFyLWl5dW4ifSwgeyJudW0i"
    "OiA2LCAicmVnaW9uIjogIk5hdm9peSB2aWxveWF0aSIsICJkaXN0cmljdCI6ICJLYXJtYW5hIHR1bWFuaSIsICJzY2hvb2wiOiAi"
    "MjMgLSBzb25saSB1bXVtdGHigJhsaW0gbWFrdGFiaSIsICJhcHBfaWQiOiAiQS0xMjk4NTc4IiwgImZ1bGxfbmFtZSI6ICJOSUxV"
    "RkFSIElCUkFHSU1PVkEgTEFUSUYgUUlaSSIsICJzdWJqZWN0IjogIkJvc2hsYW5n4oCYaWNoIHRh4oCYbGltIiwgInNjb3JlIjog"
    "ODYsICJjYXRlZ29yeSI6ICJPbGl5IHRvaWZhIiwgImNlcnRfc2VyaWVzIjogIk1NVFYtUEEtTyIsICJjZXJ0X251bWJlciI6ICIw"
    "MDQ2MzMyIiwgInllYXIiOiAyMDI2LCAicGVyaW9kIjogIllhbnZhci1peXVuIn0sIHsibnVtIjogNywgInJlZ2lvbiI6ICJOYXZv"
    "aXkgdmlsb3lhdGkiLCAiZGlzdHJpY3QiOiAiS2FybWFuYSB0dW1hbmkiLCAic2Nob29sIjogIjMzLXNvbmxpIHVtdW10YeKAmGxp"
    "bSBtYWt0YWJpIiwgImFwcF9pZCI6ICJBLTEzMDAwMTMiLCAiZnVsbF9uYW1lIjogIk1VTklTQSBRVURSQVRPVkEgQk9aT1IgUUla"
    "SSIsICJzdWJqZWN0IjogIkppc21vbml5IHRhcmJpeWEgKFVtdW10YSdsaW0pIiwgInNjb3JlIjogODgsICJjYXRlZ29yeSI6ICJC"
    "aXJpbmNoaSB0b2lmYSIsICJjZXJ0X3NlcmllcyI6ICJNTVRWLVBBLUkiLCAiY2VydF9udW1iZXIiOiAiMDIyNjU3NyIsICJ5ZWFy"
    "IjogMjAyNiwgInBlcmlvZCI6ICJZYW52YXItaXl1biJ9LCB7Im51bSI6IDgsICJyZWdpb24iOiAiTmF2b2l5IHZpbG95YXRpIiwg"
    "ImRpc3RyaWN0IjogIkthcm1hbmEgdHVtYW5pIiwgInNjaG9vbCI6ICIzMy1zb25saSB1bXVtdGHigJhsaW0gbWFrdGFiaSIsICJh"
    "cHBfaWQiOiAiQS0xMzIwMjk3IiwgImZ1bGxfbmFtZSI6ICJGQVJJREEgSkFTVVJPVkEgQU5WQVJKT04gUUlaSSIsICJzdWJqZWN0"
    "IjogIkJvc2hsYW5n4oCYaWNoIHRh4oCYbGltIiwgInNjb3JlIjogODgsICJjYXRlZ29yeSI6ICJCaXJpbmNoaSB0b2lmYSIsICJj"
    "ZXJ0X3NlcmllcyI6ICJNTVRWLVBBLUkiLCAiY2VydF9udW1iZXIiOiAiMDIyODkwNSIsICJ5ZWFyIjogMjAyNiwgInBlcmlvZCI6"
    "ICJZYW52YXItaXl1biJ9LCB7Im51bSI6IDksICJyZWdpb24iOiAiTmF2b2l5IHZpbG95YXRpIiwgImRpc3RyaWN0IjogIkthcm1h"
    "bmEgdHVtYW5pIiwgInNjaG9vbCI6ICIyNyAtIHNvbmxpIHVtdW10YeKAmGxpbSBtYWt0YWJpIiwgImFwcF9pZCI6ICJBLTEzMDEw"
    "MzUiLCAiZnVsbF9uYW1lIjogIkdVTE5PWkEgT1RBUVVMT1ZBIEJVUlhPTk9WTkEiLCAic3ViamVjdCI6ICJUYXJiaXlhIiwgInNj"
    "b3JlIjogOTQsICJjYXRlZ29yeSI6ICJPbGl5IHRvaWZhIiwgImNlcnRfc2VyaWVzIjogIk1NVFYtUEEtTyIsICJjZXJ0X251bWJl"
    "ciI6ICIwMDQ2NTQ4IiwgInllYXIiOiAyMDI2LCAicGVyaW9kIjogIllhbnZhci1peXVuIn0sIHsibnVtIjogMTAsICJyZWdpb24i"
    "OiAiTmF2b2l5IHZpbG95YXRpIiwgImRpc3RyaWN0IjogIkthcm1hbmEgdHVtYW5pIiwgInNjaG9vbCI6ICI0IC0gc29ubGkgSURV"
    "TSIsICJhcHBfaWQiOiAiQS0xMzIwNjgxIiwgImZ1bGxfbmFtZSI6ICJESUxOT1pBIEFESVpPVkEgTU9YSURJTE9WTkEiLCAic3Vi"
    "amVjdCI6ICJNYXRlbWF0aWthIiwgInNjb3JlIjogODgsICJjYXRlZ29yeSI6ICJPbGl5IHRvaWZhIiwgImNlcnRfc2VyaWVzIjog"
    "Ik1NVFYtUEEtTyIsICJjZXJ0X251bWJlciI6ICIwMDQ3ODg4IiwgInllYXIiOiAyMDI2LCAicGVyaW9kIjogIllhbnZhci1peXVu"
    "In0sIHsibnVtIjogMTEsICJyZWdpb24iOiAiTmF2b2l5IHZpbG95YXRpIiwgImRpc3RyaWN0IjogIkthcm1hbmEgdHVtYW5pIiwg"
    "InNjaG9vbCI6ICJLYXJtYW5hIHR1bWFuaSAyLXNvbiBCTVNNIiwgImFwcF9pZCI6ICJBLTEzMjA4ODgiLCAiZnVsbF9uYW1lIjog"
    "IllPUlFJTk9ZIEFYQVRPVkEgQVhSQVJPVk5BIiwgInN1YmplY3QiOiAiVGFzdmlyaXkgc2Fu4oCYYXQiLCAic2NvcmUiOiA5MCwg"
    "ImNhdGVnb3J5IjogIk9saXkgdG9pZmEiLCAiY2VydF9zZXJpZXMiOiAiTU1UVi1QQS1PIiwgImNlcnRfbnVtYmVyIjogIjAwNDc5"
    "MDQiLCAieWVhciI6IDIwMjYsICJwZXJpb2QiOiAiWWFudmFyLWl5dW4ifSwgeyJudW0iOiAxMiwgInJlZ2lvbiI6ICJOYXZvaXkg"
    "dmlsb3lhdGkiLCAiZGlzdHJpY3QiOiAiS2FybWFuYSB0dW1hbmkiLCAic2Nob29sIjogIjE2LW1ha3RhYmdhY2hhIHRhJ2xpbSB0"
    "YXNoa2lsb3RpIiwgImFwcF9pZCI6ICJBLTEzMTI1MDUiLCAiZnVsbF9uYW1lIjogIk5JTFVGQVIgT1JJUE9WQSBQQVJEQVlFVk5B"
    "IiwgInN1YmplY3QiOiAiT+KAmHFpdHV2Y2hpLWxvZ29wZWQgKE1ha3RhYmdhY2hhKSIsICJzY29yZSI6IDg2LCAiY2F0ZWdvcnki"
    "OiAiT2xpeSB0b2lmYSIsICJjZXJ0X3NlcmllcyI6ICJNTVRWLVBBLU8iLCAiY2VydF9udW1iZXIiOiAiMDA0NzM2MiIsICJ5ZWFy"
    "IjogMjAyNiwgInBlcmlvZCI6ICJZYW52YXItaXl1biJ9LCB7Im51bSI6IDEzLCAicmVnaW9uIjogIk5hdm9peSB2aWxveWF0aSIs"
    "ICJkaXN0cmljdCI6ICJLYXJtYW5hIHR1bWFuaSIsICJzY2hvb2wiOiAiMTAgLSBzb25saSB1bXVtdGHigJhsaW0gbWFrdGFiaSIs"
    "ICJhcHBfaWQiOiAiQS0xMzEwOTE0IiwgImZ1bGxfbmFtZSI6ICJTSEFYTE8gS09NSUxPVkEgU0hFUlpPRCBRSVpJIiwgInN1Ympl"
    "Y3QiOiAiT25hIHRpbGkgdmEgYWRhYml5b3QgKG/Ku3piZWsgc2luZmxhciB1Y2h1bikiLCAic2NvcmUiOiA4OCwgImNhdGVnb3J5"
    "IjogIk9saXkgdG9pZmEiLCAiY2VydF9zZXJpZXMiOiAiTU1UVi1QQS1PIiwgImNlcnRfbnVtYmVyIjogIjAwNDcyNzEiLCAieWVh"
    "ciI6IDIwMjYsICJwZXJpb2QiOiAiWWFudmFyLWl5dW4ifSwgeyJudW0iOiAxNCwgInJlZ2lvbiI6ICJOYXZvaXkgdmlsb3lhdGki"
    "LCAiZGlzdHJpY3QiOiAiS2FybWFuYSB0dW1hbmkiLCAic2Nob29sIjogIjMyLXNvbmxpIHVtdW1peSBvJ3J0YSB0YSdsaW0gbWFr"
    "dGFiaSIsICJhcHBfaWQiOiAiQS0xMzM4MzY0IiwgImZ1bGxfbmFtZSI6ICJESUxTT1JBIEJPQk9RVUxPVkEgQk9CT01VUk9EIFFJ"
    "WkkiLCAic3ViamVjdCI6ICJPbmEgdGlsaSB2YSBhZGFiaXlvdCAob8q7emJlayBzaW5mbGFyIHVjaHVuKSIsICJzY29yZSI6IDg2"
    "LCAiY2F0ZWdvcnkiOiAiT2xpeSB0b2lmYSIsICJjZXJ0X3NlcmllcyI6ICJNTVRWLVBBLU8iLCAiY2VydF9udW1iZXIiOiAiMDA0"
    "OTA0MyIsICJ5ZWFyIjogMjAyNiwgInBlcmlvZCI6ICJZYW52YXItaXl1biJ9LCB7Im51bSI6IDE1LCAicmVnaW9uIjogIk5hdm9p"
    "eSB2aWxveWF0aSIsICJkaXN0cmljdCI6ICJLYXJtYW5hIHR1bWFuaSIsICJzY2hvb2wiOiAiNCAtIHNvbmxpIElEVU0iLCAiYXBw"
    "X2lkIjogIkEtMTM2MTI3OCIsICJmdWxsX25hbWUiOiAiRElMTk9aQSBNQUpJVE9WQSBCQVhSSURESU4gUUlaSSIsICJzdWJqZWN0"
    "IjogIk9uYSB0aWxpIHZhIGFkYWJpeW90IChvyrt6YmVrIHNpbmZsYXIgdWNodW4pIiwgInNjb3JlIjogOTAsICJjYXRlZ29yeSI6"
    "ICJPbGl5IHRvaWZhIiwgImNlcnRfc2VyaWVzIjogIk1NVFYtUEEtTyIsICJjZXJ0X251bWJlciI6ICIwMDUwNDU0IiwgInllYXIi"
    "OiAyMDI2LCAicGVyaW9kIjogIllhbnZhci1peXVuIn0sIHsibnVtIjogMTYsICJyZWdpb24iOiAiTmF2b2l5IHZpbG95YXRpIiwg"
    "ImRpc3RyaWN0IjogIkthcm1hbmEgdHVtYW5pIiwgInNjaG9vbCI6ICIzIC0gc29ubGkgdW11bXRh4oCYbGltIG1ha3RhYmkiLCAi"
    "YXBwX2lkIjogIkEtMTM2NTY1OSIsICJmdWxsX25hbWUiOiAiSVJPREEgVU1BUk9WQSBUVUxLSU5PVk5BIiwgInN1YmplY3QiOiAi"
    "T25hIHRpbGkgdmEgYWRhYml5b3QgKG/Ku3piZWsgc2luZmxhciB1Y2h1bikiLCAic2NvcmUiOiA4OCwgImNhdGVnb3J5IjogIk9s"
    "aXkgdG9pZmEiLCAiY2VydF9zZXJpZXMiOiAiTU1UVi1QQS1PIiwgImNlcnRfbnVtYmVyIjogIjAwNTA3NTEiLCAieWVhciI6IDIw"
    "MjYsICJwZXJpb2QiOiAiWWFudmFyLWl5dW4ifSwgeyJudW0iOiAxNywgInJlZ2lvbiI6ICJOYXZvaXkgdmlsb3lhdGkiLCAiZGlz"
    "dHJpY3QiOiAiS2FybWFuYSB0dW1hbmkiLCAic2Nob29sIjogIjYgLSBzb25saSB1bXVtdGHigJhsaW0gbWFrdGFiaSIsICJhcHBf"
    "aWQiOiAiQS0xMzE4NzQzIiwgImZ1bGxfbmFtZSI6ICJTSVRPUkEgSk/igJhSQVlFVkEgQkFYVElMTE8gUUlaSSIsICJzdWJqZWN0"
    "IjogIkppc21vbml5IHRhcmJpeWEgKFVtdW10YSdsaW0pIiwgInNjb3JlIjogODcsICJjYXRlZ29yeSI6ICJPbGl5IHRvaWZhIiwg"
    "ImNlcnRfc2VyaWVzIjogIk1NVFYtUEEtTyIsICJjZXJ0X251bWJlciI6ICIwMDQ3NzYwIiwgInllYXIiOiAyMDI2LCAicGVyaW9k"
    "IjogIllhbnZhci1peXVuIn0sIHsibnVtIjogMTgsICJyZWdpb24iOiAiTmF2b2l5IHZpbG95YXRpIiwgImRpc3RyaWN0IjogIkth"
    "cm1hbmEgdHVtYW5pIiwgInNjaG9vbCI6ICIyIC0gc29ubGkgSURVTSIsICJhcHBfaWQiOiAiQS0xMzQ3MTk0IiwgImZ1bGxfbmFt"
    "ZSI6ICJJUk9EQSBJRFJJU09WQSBPQklUT1ZOQSIsICJzdWJqZWN0IjogIlRhcmJpeWEiLCAic2NvcmUiOiA4NiwgImNhdGVnb3J5"
    "IjogIk9saXkgdG9pZmEiLCAiY2VydF9zZXJpZXMiOiAiTU1UVi1QQS1PIiwgImNlcnRfbnVtYmVyIjogIjAwNDk2MTIiLCAieWVh"
    "ciI6IDIwMjYsICJwZXJpb2QiOiAiWWFudmFyLWl5dW4ifSwgeyJudW0iOiAxOSwgInJlZ2lvbiI6ICJOYXZvaXkgdmlsb3lhdGki"
    "LCAiZGlzdHJpY3QiOiAiS2FybWFuYSB0dW1hbmkiLCAic2Nob29sIjogIjEgLSBzb25saSB1bXVtdGHigJhsaW0gbWFrdGFiaSIs"
    "ICJhcHBfaWQiOiAiQS0xMzU3NzkxIiwgImZ1bGxfbmFtZSI6ICJGSVJVWkEgQURJWk9WQSBBRElaT1ZOQSIsICJzdWJqZWN0Ijog"
    "IlRhcmJpeWEiLCAic2NvcmUiOiA5MiwgImNhdGVnb3J5IjogIk9saXkgdG9pZmEiLCAiY2VydF9zZXJpZXMiOiAiTU1UVi1QQS1P"
    "IiwgImNlcnRfbnVtYmVyIjogIjAwNTAyMDQiLCAieWVhciI6IDIwMjYsICJwZXJpb2QiOiAiWWFudmFyLWl5dW4ifSwgeyJudW0i"
    "OiAyMCwgInJlZ2lvbiI6ICJOYXZvaXkgdmlsb3lhdGkiLCAiZGlzdHJpY3QiOiAiS2FybWFuYSB0dW1hbmkiLCAic2Nob29sIjog"
    "IjE3IC0gc29ubGkgdW11bXRh4oCYbGltIG1ha3RhYmkiLCAiYXBwX2lkIjogIkEtMTM0ODcwNCIsICJmdWxsX25hbWUiOiAiU0hB"
    "WFpPRCBaT0tJUk9WIEFMSVNIRVIgT+KAmEfigJhMSSIsICJzdWJqZWN0IjogIlJ1cyB0aWxpIChtaWxsaXkgbWFrdGFibGFyZGEp"
    "IiwgInNjb3JlIjogOTIsICJjYXRlZ29yeSI6ICJCaXJpbmNoaSB0b2lmYSIsICJjZXJ0X3NlcmllcyI6ICJNTVRWLVBBLUkiLCAi"
    "Y2VydF9udW1iZXIiOiAiMDIzMTkzMyIsICJ5ZWFyIjogMjAyNiwgInBlcmlvZCI6ICJZYW52YXItaXl1biJ9LCB7Im51bSI6IDIx"
    "LCAicmVnaW9uIjogIk5hdm9peSB2aWxveWF0aSIsICJkaXN0cmljdCI6ICJLYXJtYW5hIHR1bWFuaSIsICJzY2hvb2wiOiAiMjIg"
    "LSBzb25saSB1bXVtdGHigJhsaW0gbWFrdGFiaSIsICJhcHBfaWQiOiAiQS0xMzQ5NjA1IiwgImZ1bGxfbmFtZSI6ICJHT+KAmFpB"
    "TCBSQUhNQVRVTExPWUVWQSBPWk9EIFFJWkkiLCAic3ViamVjdCI6ICJNdXNpcWEgbWFkYW5peWF0aSIsICJzY29yZSI6IDg2LCAi"
    "Y2F0ZWdvcnkiOiAiT2xpeSB0b2lmYSIsICJjZXJ0X3NlcmllcyI6ICJNTVRWLVBBLU8iLCAiY2VydF9udW1iZXIiOiAiMDA0OTcz"
    "NSIsICJ5ZWFyIjogMjAyNiwgInBlcmlvZCI6ICJZYW52YXItaXl1biJ9LCB7Im51bSI6IDIyLCAicmVnaW9uIjogIk5hdm9peSB2"
    "aWxveWF0aSIsICJkaXN0cmljdCI6ICJLYXJtYW5hIHR1bWFuaSIsICJzY2hvb2wiOiAiMzEgLSBzb25saSB1bXVtdGHigJhsaW0g"
    "bWFrdGFiaSIsICJhcHBfaWQiOiAiQS0xMzc0MTU2IiwgImZ1bGxfbmFtZSI6ICJSQU1BWk9OIEFCRFVSQVhNT05PViBJU1JPSUwg"
    "T+KAmEfigJhMSSIsICJzdWJqZWN0IjogIkppc21vbml5IHRhcmJpeWEgKFVtdW10YSdsaW0pIiwgInNjb3JlIjogODYsICJjYXRl"
    "Z29yeSI6ICJPbGl5IHRvaWZhIiwgImNlcnRfc2VyaWVzIjogIk1NVFYtUEEtTyIsICJjZXJ0X251bWJlciI6ICIwMDUxMzY0Iiwg"
    "InllYXIiOiAyMDI2LCAicGVyaW9kIjogIllhbnZhci1peXVuIn0sIHsibnVtIjogMjMsICJyZWdpb24iOiAiTmF2b2l5IHZpbG95"
    "YXRpIiwgImRpc3RyaWN0IjogIkthcm1hbmEgdHVtYW5pIiwgInNjaG9vbCI6ICIyMSAtIHNvbmxpIHVtdW10YeKAmGxpbSBtYWt0"
    "YWJpIiwgImFwcF9pZCI6ICJBLTEzNjg0MDkiLCAiZnVsbF9uYW1lIjogIkZBUlhPRCBSQVhNT05PViBTQURSSVRESU5PVklDSCIs"
    "ICJzdWJqZWN0IjogIlRhcml4IiwgInNjb3JlIjogOTIsICJjYXRlZ29yeSI6ICJPbGl5IHRvaWZhIiwgImNlcnRfc2VyaWVzIjog"
    "Ik1NVFYtUEEtTyIsICJjZXJ0X251bWJlciI6ICIwMDUwOTU1IiwgInllYXIiOiAyMDI2LCAicGVyaW9kIjogIllhbnZhci1peXVu"
    "In0sIHsibnVtIjogMjQsICJyZWdpb24iOiAiTmF2b2l5IHZpbG95YXRpIiwgImRpc3RyaWN0IjogIkthcm1hbmEgdHVtYW5pIiwg"
    "InNjaG9vbCI6ICIxNSAtIHNvbmxpIHVtdW10YeKAmGxpbSBtYWt0YWJpIiwgImFwcF9pZCI6ICJBLTE0Mjc2OTIiLCAiZnVsbF9u"
    "YW1lIjogIklST0RBIEhBWlJBVE9WQSBBU0FUSUxMTyBRSVpJIiwgInN1YmplY3QiOiAiT25hIHRpbGkgdmEgYWRhYml5b3QgKG/K"
    "u3piZWsgc2luZmxhciB1Y2h1bikiLCAic2NvcmUiOiA5NCwgImNhdGVnb3J5IjogIkJpcmluY2hpIHRvaWZhIiwgImNlcnRfc2Vy"
    "aWVzIjogIk1NVFYtUEEtSSIsICJjZXJ0X251bWJlciI6ICIwMjQwNTAzIiwgInllYXIiOiAyMDI2LCAicGVyaW9kIjogIllhbnZh"
    "ci1peXVuIn0sIHsibnVtIjogMjUsICJyZWdpb24iOiAiTmF2b2l5IHZpbG95YXRpIiwgImRpc3RyaWN0IjogIkthcm1hbmEgdHVt"
    "YW5pIiwgInNjaG9vbCI6ICIxMyAtIHNvbmxpIHVtdW10YeKAmGxpbSBtYWt0YWJpIiwgImFwcF9pZCI6ICJBLTEzODEzMzkiLCAi"
    "ZnVsbF9uYW1lIjogIkVMRE9SIFNBRkFST1YgQVNST1IgT+KAmEfigJhMSSIsICJzdWJqZWN0IjogIkZpemlrYSIsICJzY29yZSI6"
    "IDk2LCAiY2F0ZWdvcnkiOiAiT2xpeSB0b2lmYSIsICJjZXJ0X3NlcmllcyI6ICJNTVRWLVBBLU8iLCAiY2VydF9udW1iZXIiOiAi"
    "MDA1MTg3MiIsICJ5ZWFyIjogMjAyNiwgInBlcmlvZCI6ICJZYW52YXItaXl1biJ9LCB7Im51bSI6IDI2LCAicmVnaW9uIjogIk5h"
    "dm9peSB2aWxveWF0aSIsICJkaXN0cmljdCI6ICJLYXJtYW5hIHR1bWFuaSIsICJzY2hvb2wiOiAiMzEgLSBzb25saSB1bXVtdGHi"
    "gJhsaW0gbWFrdGFiaSIsICJhcHBfaWQiOiAiQS0xMzg4MjgzIiwgImZ1bGxfbmFtZSI6ICJaQVJOSUdPUiBCQVhSSURESU5PVkEg"
    "QkFYU0hVTExPIFFJWkkiLCAic3ViamVjdCI6ICJKaXNtb25peSB0YXJiaXlhIChVbXVtdGEnbGltKSIsICJzY29yZSI6IDg2LCAi"
    "Y2F0ZWdvcnkiOiAiQmlyaW5jaGkgdG9pZmEiLCAiY2VydF9zZXJpZXMiOiAiTU1UVi1QQS1JIiwgImNlcnRfbnVtYmVyIjogIjAy"
    "MzYyNTciLCAieWVhciI6IDIwMjYsICJwZXJpb2QiOiAiWWFudmFyLWl5dW4ifSwgeyJudW0iOiAyNywgInJlZ2lvbiI6ICJOYXZv"
    "aXkgdmlsb3lhdGkiLCAiZGlzdHJpY3QiOiAiS2FybWFuYSB0dW1hbmkiLCAic2Nob29sIjogIjE2IC0gc29ubGkgdW11bXRh4oCY"
    "bGltIG1ha3RhYmkiLCAiYXBwX2lkIjogIkEtMTM5OTI3OCIsICJmdWxsX25hbWUiOiAiTUFSR+KAmFVCQSBSQUpBQk9WQSBGQVJY"
    "T0RPVk5BIiwgInN1YmplY3QiOiAiTXVzaXFhIG1hZGFuaXlhdGkiLCAic2NvcmUiOiA5MCwgImNhdGVnb3J5IjogIk9saXkgdG9p"
    "ZmEiLCAiY2VydF9zZXJpZXMiOiAiTU1UVi1QQS1PIiwgImNlcnRfbnVtYmVyIjogIjAwNTI5OTIiLCAieWVhciI6IDIwMjYsICJw"
    "ZXJpb2QiOiAiWWFudmFyLWl5dW4ifSwgeyJudW0iOiAyOCwgInJlZ2lvbiI6ICJOYXZvaXkgdmlsb3lhdGkiLCAiZGlzdHJpY3Qi"
    "OiAiS2FybWFuYSB0dW1hbmkiLCAic2Nob29sIjogIjggLSBzb25saSB1bXVtdGHigJhsaW0gbWFrdGFiaSIsICJhcHBfaWQiOiAi"
    "QS0xNDExMTczIiwgImZ1bGxfbmFtZSI6ICJVTFVH4oCYQkVLIFBJUk1BVE9WIE1VUk9ESUxPWUVWSUNIIiwgInN1YmplY3QiOiAi"
    "TXVzaXFhIG1hZGFuaXlhdGkiLCAic2NvcmUiOiA4NiwgImNhdGVnb3J5IjogIk9saXkgdG9pZmEiLCAiY2VydF9zZXJpZXMiOiAi"
    "TU1UVi1QQS1PIiwgImNlcnRfbnVtYmVyIjogIjAwNTM2NjQiLCAieWVhciI6IDIwMjYsICJwZXJpb2QiOiAiWWFudmFyLWl5dW4i"
    "fSwgeyJudW0iOiAyOSwgInJlZ2lvbiI6ICJOYXZvaXkgdmlsb3lhdGkiLCAiZGlzdHJpY3QiOiAiS2FybWFuYSB0dW1hbmkiLCAi"
    "c2Nob29sIjogIjMzLXNvbmxpIHVtdW10YeKAmGxpbSBtYWt0YWJpIiwgImFwcF9pZCI6ICJBLTE0MTY3MjgiLCAiZnVsbF9uYW1l"
    "IjogIlNBUlZJTk9aIFNPTElZRVZBIFNVTFRPTiBRSVpJIiwgInN1YmplY3QiOiAiT25hIHRpbGkgdmEgYWRhYml5b3QgKG/Ku3pi"
    "ZWsgc2luZmxhciB1Y2h1bikiLCAic2NvcmUiOiA4NiwgImNhdGVnb3J5IjogIk9saXkgdG9pZmEiLCAiY2VydF9zZXJpZXMiOiAi"
    "TU1UVi1QQS1PIiwgImNlcnRfbnVtYmVyIjogIjAwNTM5MzQiLCAieWVhciI6IDIwMjYsICJwZXJpb2QiOiAiWWFudmFyLWl5dW4i"
    "fSwgeyJudW0iOiAzMCwgInJlZ2lvbiI6ICJOYXZvaXkgdmlsb3lhdGkiLCAiZGlzdHJpY3QiOiAiS2FybWFuYSB0dW1hbmkiLCAi"
    "c2Nob29sIjogIjcgLSBzb25saSB1bXVtdGHigJhsaW0gbWFrdGFiaSIsICJhcHBfaWQiOiAiQS0xNDcyMzI4IiwgImZ1bGxfbmFt"
    "ZSI6ICJOQVJHSVpBIEJBWFJPTk9WQSBCQVhUSVlPUk9WTkEiLCAic3ViamVjdCI6ICJCb3NobGFuZ+KAmGljaCB0YeKAmGxpbSIs"
    "ICJzY29yZSI6IDg2LCAiY2F0ZWdvcnkiOiAiT2xpeSB0b2lmYSIsICJjZXJ0X3NlcmllcyI6ICJNTVRWLVBBLU8iLCAiY2VydF9u"
    "dW1iZXIiOiAiMDA1NzM1NiIsICJ5ZWFyIjogMjAyNiwgInBlcmlvZCI6ICJZYW52YXItaXl1biJ9LCB7Im51bSI6IDMxLCAicmVn"
    "aW9uIjogIk5hdm9peSB2aWxveWF0aSIsICJkaXN0cmljdCI6ICJLYXJtYW5hIHR1bWFuaSIsICJzY2hvb2wiOiAiMTUgLSBzb25s"
    "aSB1bXVtdGHigJhsaW0gbWFrdGFiaSIsICJhcHBfaWQiOiAiQS0xNDc5ODY4IiwgImZ1bGxfbmFtZSI6ICJHVUxIQVlPIFhPTERP"
    "UkFMSVlFVkEgUkFWU0hBTiBRSVpJIiwgInN1YmplY3QiOiAiTXVzaXFhIG1hZGFuaXlhdGkiLCAic2NvcmUiOiA4OSwgImNhdGVn"
    "b3J5IjogIk9saXkgdG9pZmEiLCAiY2VydF9zZXJpZXMiOiAiTU1UVi1QQS1PIiwgImNlcnRfbnVtYmVyIjogIjAwNTc4NTMiLCAi"
    "eWVhciI6IDIwMjYsICJwZXJpb2QiOiAiWWFudmFyLWl5dW4ifSwgeyJudW0iOiAzMiwgInJlZ2lvbiI6ICJOYXZvaXkgdmlsb3lh"
    "dGkiLCAiZGlzdHJpY3QiOiAiS2FybWFuYSB0dW1hbmkiLCAic2Nob29sIjogIjI4IC0gc29ubGkgdW11bXRh4oCYbGltIG1ha3Rh"
    "YmkiLCAiYXBwX2lkIjogIkEtMTQ0MjY1NiIsICJmdWxsX25hbWUiOiAiTUFSSk9OQSBP4oCYUklOT1ZBIFNBWUZVTExBIFFJWkki"
    "LCAic3ViamVjdCI6ICJSdXMgdGlsaSAobWlsbGl5IG1ha3RhYmxhcmRhKSIsICJzY29yZSI6IDkwLCAiY2F0ZWdvcnkiOiAiT2xp"
    "eSB0b2lmYSIsICJjZXJ0X3NlcmllcyI6ICJNTVRWLVBBLU8iLCAiY2VydF9udW1iZXIiOiAiMDA1NTU2OCIsICJ5ZWFyIjogMjAy"
    "NiwgInBlcmlvZCI6ICJZYW52YXItaXl1biJ9LCB7Im51bSI6IDMzLCAicmVnaW9uIjogIk5hdm9peSB2aWxveWF0aSIsICJkaXN0"
    "cmljdCI6ICJLYXJtYW5hIHR1bWFuaSIsICJzY2hvb2wiOiAiMzMtc29ubGkgdW11bXRh4oCYbGltIG1ha3RhYmkiLCAiYXBwX2lk"
    "IjogIkEtMTUzNzcwMyIsICJmdWxsX25hbWUiOiAiTVVST0RVTExBIEFTVEFOT1YgWklZQURVTExBWUVWSUNIIiwgInN1YmplY3Qi"
    "OiAiSmlzbW9uaXkgdGFyYml5YSAoVW11bXRhJ2xpbSkiLCAic2NvcmUiOiA4NiwgImNhdGVnb3J5IjogIkJpcmluY2hpIHRvaWZh"
    "IiwgImNlcnRfc2VyaWVzIjogIk1NVFYtUEEtSSIsICJjZXJ0X251bWJlciI6ICIwMjUwOTUzIiwgInllYXIiOiAyMDI2LCAicGVy"
    "aW9kIjogIllhbnZhci1peXVuIn0sIHsibnVtIjogMzQsICJyZWdpb24iOiAiTmF2b2l5IHZpbG95YXRpIiwgImRpc3RyaWN0Ijog"
    "Ikthcm1hbmEgdHVtYW5pIiwgInNjaG9vbCI6ICJOYXZvaXkgUmlzaW5nIiwgImFwcF9pZCI6ICJBLTE0MzkyMDciLCAiZnVsbF9u"
    "YW1lIjogIkRJTE5PWkEgSVNMT01PVkEgUVVWT05ESVEgUUlaSSIsICJzdWJqZWN0IjogIkluZ2xpeiB0aWxpIChVbXVtdGEnbGlt"
    "KSIsICJzY29yZSI6IDkyLCAiY2F0ZWdvcnkiOiAiQmlyaW5jaGkgdG9pZmEiLCAiY2VydF9zZXJpZXMiOiAiTU1UVi1QQS1JIiwg"
    "ImNlcnRfbnVtYmVyIjogIjAyNDE3ODUiLCAieWVhciI6IDIwMjYsICJwZXJpb2QiOiAiWWFudmFyLWl5dW4ifSwgeyJudW0iOiAz"
    "NSwgInJlZ2lvbiI6ICJOYXZvaXkgdmlsb3lhdGkiLCAiZGlzdHJpY3QiOiAiS2FybWFuYSB0dW1hbmkiLCAic2Nob29sIjogIjQg"
    "LSBzb25saSBJRFVNIiwgImFwcF9pZCI6ICJBLTE1NDc5NDciLCAiZnVsbF9uYW1lIjogIklCT0RVTExPIElLUk9NT1YgRlVSUUFU"
    "T1ZJQ0giLCAic3ViamVjdCI6ICJKaXNtb25peSB0YXJiaXlhIChVbXVtdGEnbGltKSIsICJzY29yZSI6IDg3LCAiY2F0ZWdvcnki"
    "OiAiT2xpeSB0b2lmYSIsICJjZXJ0X3NlcmllcyI6ICJNTVRWLVBBLU8iLCAiY2VydF9udW1iZXIiOiAiMDA2MTEwNyIsICJ5ZWFy"
    "IjogMjAyNiwgInBlcmlvZCI6ICJZYW52YXItaXl1biJ9LCB7Im51bSI6IDM2LCAicmVnaW9uIjogIk5hdm9peSB2aWxveWF0aSIs"
    "ICJkaXN0cmljdCI6ICJLYXJtYW5hIHR1bWFuaSIsICJzY2hvb2wiOiAiMiAtIHNvbmxpIElEVU0iLCAiYXBwX2lkIjogIkEtMTQ0"
    "ODg4OCIsICJmdWxsX25hbWUiOiAiRElMT1JPTSBOSUdNQVRPVkEgQVpJTU9WTkEiLCAic3ViamVjdCI6ICJPbmEgdGlsaSB2YSBh"
    "ZGFiaXlvdCAob8q7emJlayBzaW5mbGFyIHVjaHVuKSIsICJzY29yZSI6IDg4LCAiY2F0ZWdvcnkiOiAiT2xpeSB0b2lmYSIsICJj"
    "ZXJ0X3NlcmllcyI6ICJNTVRWLVBBLU8iLCAiY2VydF9udW1iZXIiOiAiMDA1NTk1MSIsICJ5ZWFyIjogMjAyNiwgInBlcmlvZCI6"
    "ICJZYW52YXItaXl1biJ9LCB7Im51bSI6IDM3LCAicmVnaW9uIjogIk5hdm9peSB2aWxveWF0aSIsICJkaXN0cmljdCI6ICJLYXJt"
    "YW5hIHR1bWFuaSIsICJzY2hvb2wiOiAiMTkgLSBzb25saSB1bXVtdGHigJhsaW0gbWFrdGFiaSIsICJhcHBfaWQiOiAiQS0xNDc3"
    "OTU2IiwgImZ1bGxfbmFtZSI6ICJTSEVSWk9EIFNIT0RJWUVWIE1BWE1VREpPTiBP4oCYR+KAmExJIiwgInN1YmplY3QiOiAiRml6"
    "aWthIiwgInNjb3JlIjogODYsICJjYXRlZ29yeSI6ICJPbGl5IHRvaWZhIiwgImNlcnRfc2VyaWVzIjogIk1NVFYtUEEtTyIsICJj"
    "ZXJ0X251bWJlciI6ICIwMDU3NzMxIiwgInllYXIiOiAyMDI2LCAicGVyaW9kIjogIllhbnZhci1peXVuIn0sIHsibnVtIjogMzgs"
    "ICJyZWdpb24iOiAiTmF2b2l5IHZpbG95YXRpIiwgImRpc3RyaWN0IjogIkthcm1hbmEgdHVtYW5pIiwgInNjaG9vbCI6ICIxOSAt"
    "IHNvbmxpIHVtdW10YeKAmGxpbSBtYWt0YWJpIiwgImFwcF9pZCI6ICJBLTE1NDM0MjMiLCAiZnVsbF9uYW1lIjogIk1BRlRVTkEg"
    "RVNIUU9CSUxPVkEgRkFSWE9EIFFJWkkiLCAic3ViamVjdCI6ICJPbmEgdGlsaSB2YSBhZGFiaXlvdCAob8q7emJlayBzaW5mbGFy"
    "IHVjaHVuKSIsICJzY29yZSI6IDg2LCAiY2F0ZWdvcnkiOiAiT2xpeSB0b2lmYSIsICJjZXJ0X3NlcmllcyI6ICJNTVRWLVBBLU8i"
    "LCAiY2VydF9udW1iZXIiOiAiMDA2MDg5MSIsICJ5ZWFyIjogMjAyNiwgInBlcmlvZCI6ICJZYW52YXItaXl1biJ9XX07CmxldCBB"
    "VFRfREFUQSA9IEVNQkVEREVEX0FUVEVTVEFUSU9OOwoKY29uc3QgU0NIT09MUyA9IEFycmF5LmZyb20oe2xlbmd0aDogMzN9LCAo"
    "XywgaSkgPT4gYCR7aSArIDF9LW1ha3RhYmApOwpjb25zdCBIRUFWWV9TVUJKRUNUUyA9IG5ldyBTZXQoWyJNYXRlbWF0aWthIiwg"
    "IkZpemlrYSIsICJLaW15byIsICJJbmZvcm1hdGlrYSJdKTsKY29uc3QgU1VCSkVDVFMgPSBbCiAgIk1hdGVtYXRpa2EiLCAiRml6"
    "aWthIiwgIkluZm9ybWF0aWthIiwgIktpbXlvIiwgIkJpb2xvZ2l5YSIsCiAgIk9uYSB0aWxpIHZhIGFkYWJpeW90IiwgIlRhcml4"
    "IiwgIkdlb2dyYWZpeWEiLCAiSW5nbGl6IHRpbGkiLAogICJSdXMgdGlsaSIsICJUZXhub2xvZ2l5YSIsICJNdXNpcWEgbWFkYW5p"
    "eWF0aSIsCiAgIlRhc3Zpcml5IHNhbidhdCB2YSBjaGl6bWFjaGlsaWsiLCAiSmlzbW9uaXkgdGFyYml5YSIsICJUYXJiaXlhIC8g"
    "SHVxdXEiCl07Cgpjb25zdCBDT1JFX0JBTksgPSB7CiAgIk1hdGVtYXRpa2EiOiBbCiAgICBbIjJ4ICsgNiA9IDE0IHRlbmdsYW1h"
    "bmluZyBpbGRpemluaSB0b3BpbmcuIiwgInggPSA0IiwgWyJ4ID0gMTAiLCAieCA9IDIiLCAieCA9IC00Il1dLAogICAgWyJUb21v"
    "bmkgNiBzbSBibydsZ2FuIGt2YWRyYXRuaW5nIHl1emluaSB0b3BpbmcuIiwgIjM2IHNtwrIiLCBbIjI0IHNtwrIiLCAiMTggc23C"
    "siIsICIxMiBzbcKyIl1dLAogICAgWyIxNSB2YSAyMCBzb25sYXJpbmluZyBFS1VCIHFpeW1hdGluaSBhbmlxbGFuZy4iLCAiNSIs"
    "IFsiMTAiLCAiNjAiLCAiMTUiXV0sCiAgICBbIlRlbmcgeW9ubGkgdWNoYnVyY2hha25pbmcgYXNvc2lkYWdpIGJ1cmNoYWdpIDUw"
    "wrAgYm8nbHNhLCB1Y2hpZGFnaSBidXJjaGFnaSBuZWNoYSBncmFkdXM/IiwgIjgwwrAiLCBbIjUwwrAiLCAiNjXCsCIsICIxMzDC"
    "sCJdXSwKICAgIFsiZih4KSA9IDN4IC0gNSBmdW5rc2l5YW5pbmcgeCA9IDQgbnVxdGFkYWdpIHFpeW1hdGluaSB0b3BpbmcuIiwg"
    "IjciLCBbIjE3IiwgIjEyIiwgIi03Il1dLAogICAgWyIwLjM1IG8nbmxpIGthc3JuaSBmb2l6IGtvJ3JpbmlzaGlkYSB5b3ppbmcu"
    "IiwgIjM1JSIsIFsiMy41JSIsICIzNTAlIiwgIjAuMzUlIl1dLAogICAgWyJSYWRpdXNpIDUgc20gYm8nbGdhbiBkb2lyYSB5dXpp"
    "bmkgKM+AIG9ycWFsaSkgdG9waW5nLiIsICIyNc+AIHNtwrIiLCBbIjEwz4Agc23CsiIsICI1z4Agc23CsiIsICI1MM+AIHNtwrIi"
    "XV0sCiAgICBbImxvZ+KCgigzMikgaWZvZGFuaW5nIHFpeW1hdGkgbmVjaGFnYSB0ZW5nPyIsICI1IiwgWyI0IiwgIjYiLCAiMTYi"
    "XV0KICBdLAogICJGaXppa2EiOiBbCiAgICBbIk55dXRvbm5pbmcgaWtraW5jaGkgcW9udW5pIGZvcm11bGFzaW5pIGtvJ3JzYXRp"
    "bmcuIiwgIkYgPSBtIMK3IGEiLCBbIkYgPSBtIC8gZyIsICJQID0gbSDCtyBnIiwgIkEgPSBGIMK3IFMiXV0sCiAgICBbIkVsZWt0"
    "ciB0b2tpIGt1Y2hpbmluZyBTSSBiaXJsaWdpIHFheXNpPyIsICJBbXBlciAoQSkiLCBbIlZvbHQgKFYpIiwgIk9tICjOqSkiLCAi"
    "Sm91bCAoSikiXV0sCiAgICBbIjIwIG0vcyB0ZXpsaWsgYmlsYW4gMyBzIHRla2lzIGhhcmFrYXRsYW5nYW4gamlzbSBxYW5kYXkg"
    "eW8nbCBib3NhZGk/IiwgIjYwIG0iLCBbIjIzIG0iLCAiNi42NyBtIiwgIjEyMCBtIl1dLAogICAgWyJNb2RkYW5pbmcgemljaGxp"
    "ayBmb3JtdWxhc2luaSBrbydyc2F0aW5nLiIsICLPgSA9IG0gLyBWIiwgWyLPgSA9IG0gwrcgViIsICLPgSA9IFYgLyBtIiwgIs+B"
    "ID0gRiAvIFMiXV0sCiAgICBbIk9tIHFvbnVuaWdhIGtvJ3JhIHphbmppciBxaXNtaWRhZ2kgdG9rIGt1Y2hpIHFhbmRheSB0b3Bp"
    "bGFkaT8iLCAiSSA9IFUgLyBSIiwgWyJJID0gVSDCtyBSIiwgIkkgPSBSIC8gVSIsICJJID0gUCDCtyB0Il1dLAogICAgWyJRdXZ2"
    "YXRuaW5nIFNJIHRpemltaWRhZ2kgbydsY2hvdiBiaXJsaWdpIG5pbWE/IiwgIlZhdHQgKFcpIiwgWyJOeXV0b24gKE4pIiwgIlBh"
    "c2thbCAoUGEpIiwgIkpvdWwgKEopIl1dCiAgXSwKICAiSW5mb3JtYXRpa2EiOiBbCiAgICBbIjEgYmF5dCBuZWNoYSBiaXRkYW4g"
    "aWJvcmF0PyIsICI4IGJpdCIsIFsiMTAgYml0IiwgIjE2IGJpdCIsICIxMDI0IGJpdCJdXSwKICAgIFsiTydubGlrIDEwIHNvbmkg"
    "aWtraWxpayBzYW5vcSB0aXppbWlkYSBxYW5kYXkgeW96aWxhZGk/IiwgIjEwMTAiLCBbIjExMDAiLCAiMTAwMSIsICIxMTEwIl1d"
    "LAogICAgWyJQeXRob24gdGlsaWRhIHJvJ3l4YXQgb3hpcmlnYSBlbGVtZW50IHFvJ3NoaXNoIG1ldG9kaSBxYXlzaT8iLCAiYXBw"
    "ZW5kKCkiLCBbInB1c2goKSIsICJhZGQoKSIsICJleHRlbmRfb25lKCkiXV0sCiAgICBbIkhUVFAgcHJvdG9rb2xpIG9kYXRkYSBx"
    "YXlzaSBzdGFuZGFydCBwb3J0ZGEgaXNobGF5ZGk/IiwgIjgwIiwgWyIyMSIsICI0NDMiLCAiMjIiXV0sCiAgICBbIk1hbnRpcWl5"
    "ICdBTkQnIChWQSkgYW1hbGkgcWFjaG9uIDEgKFRydWUpIHFheXRhcmFkaT8iLCAiSWtrYWxhIG9wZXJhbmQgaGFtIDEgYm8nbGdh"
    "bmRhIiwgWyJIZWNoIGJpcmkgMSBibydsbWFnYW5kYSIsICJGYXFhdCBiaXR0YXNpIDEgYm8nbGdhbmRhIiwgIkhhciBkb2ltIl1d"
    "CiAgXSwKICAiS2lteW8iOiBbCiAgICBbIlN1diBtb2xla3VsYXNpbmluZyBraW15b3ZpeSBmb3JtdWxhc2kgcWF5c2k/IiwgIkji"
    "goJPIiwgWyJDT+KCgiIsICJOYUNsIiwgIkjigoJTT+KChCJdXSwKICAgIFsiRGF2cml5IGphZHZhbGRhIGtpc2xvcm9kbmluZyB0"
    "YXJ0aWIgcmFxYW1pIG5lY2hhZ2EgdGVuZz8iLCAiOCIsIFsiNiIsICIxNiIsICIxMiJdXSwKICAgIFsiTmV5dHJhbCBtdWhpdGRh"
    "IGxha211cyBpbmRpa2F0b3JpIHFhbmRheSByYW5nZGEgYm8nbGFkaT8iLCAiQmluYWZzaGEiLCBbIlFpemlsIiwgIktvJ2siLCAi"
    "U2FyaXEiXV0sCiAgICBbIk9zaCB0dXppbmluZyBraW15b3ZpeSBmb3JtdWxhc2kgcWF5c2k/IiwgIk5hQ2wiLCBbIktDbCIsICJD"
    "YUNP4oKDIiwgIk5hT0giXV0sCiAgICBbInBIIHFpeW1hdGkgNyBkYW4ga2ljaGlrIGJvJ2xnYW4gbXVoaXQgcWFuZGF5IG11aGl0"
    "IGhpc29ibGFuYWRpPyIsICJLaXNsb3RhbGkiLCBbIklzaHFvcml5IiwgIk5leXRyYWwiLCAiVHV6bGkiXV0KICBdLAogICJCaW9s"
    "b2dpeWEiOiBbCiAgICBbIkh1amF5cmFkYSBBVEYgZW5lcmdpeWFzaW5pIHNpbnRlemxvdmNoaSBvcmdhbm9pZCBxYXlzaT8iLCAi"
    "TWl0b3hvbmRyaXlhIiwgWyJSaWJvc29tYSIsICJMaXpvc29tYSIsICJWYWt1b2xhIl1dLAogICAgWyJPJ3NpbWxpa2xhcmRhIGZv"
    "dG9zaW50ZXogamFyYXlvbmkgYXNvc2FuIHFheWVyZGEga2VjaGFkaT8iLCAiQmFyZyB4bG9yb3BsYXN0bGFyaWRhIiwgWyJJbGRp"
    "eiB0dWtjaGFsYXJpZGEiLCAiUG8nc3Rsb3FkYSIsICJVcnVnJyBwbydzdGlkYSJdXSwKICAgIFsiSW5zb24geXVyYWdpIG5lY2h0"
    "YSBrYW1lcmFkYW4gaWJvcmF0PyIsICI0IGthbWVyYWxpIiwgWyIyIGthbWVyYWxpIiwgIjMga2FtZXJhbGkiLCAiNSBrYW1lcmFs"
    "aSJdXSwKICAgIFsiSXJzaXkgYXhib3JvdG5pIHNhcWxvdmNoaSBhc29zaXkgbW9sZWt1bGEgcWF5c2k/IiwgIkROSyIsIFsiR2x1"
    "a296YSIsICJLcmF4bWFsIiwgIlZpdGFtaW4iXV0KICBdLAogICJPbmEgdGlsaSB2YSBhZGFiaXlvdCI6IFsKICAgIFsiR2Fwbmlu"
    "ZyBib3NoIGJvJ2xha2xhcmkgcWF5c2lsYXI/IiwgIkVnYSB2YSBrZXNpbSIsIFsiQW5pcWxvdmNoaSB2YSB0bydsZGlydXZjaGki"
    "LCAiSG9sIHZhIHVuZGFsbWEiLCAiS2lyaXNoIHNvJ3ogdmEgYm9nJ2xvdmNoaSJdXSwKICAgIFsiJ1hhbXNhJyBkb3N0b25sYXIg"
    "dHVya3VtaW5pbmcgbXVhbGxpZmkga2ltPyIsICJBbGlzaGVyIE5hdm9peSIsIFsiTHV0Zml5IiwgIk1hc2hyYWIiLCAiT2dhaGl5"
    "Il1dLAogICAgWyJNdXN0YXFpbCBzbyd6IHR1cmt1bWxhcmkga2VsdGlyaWxnYW4gcWF0b3JuaSB0b3BpbmcuIiwgIk90LCBzaWZh"
    "dCwgc29uLCBmZSdsIiwgWyJCb2cnbG92Y2hpLCBrbydtYWtjaGksIHl1a2xhbWEiLCAiVW5kb3YsIHRhcWxpZCwgbW9kYWwiLCAi"
    "QWZmaWtzLCBwcmVmaWtzIl1dLAogICAgWyInQm9idXJub21hJyBhc2FyaSBxYXlzaSBqYW5yZ2EgbWFuc3ViPyIsICJUYXJpeGl5"
    "LWJhZGlpeSBtZW11YXIiLCBbIkVydGFrIiwgIk1hc2FsIiwgIlNvbmV0Il1dCiAgXSwKICAiVGFyaXgiOiBbCiAgICBbIkFtaXIg"
    "VGVtdXIgZGF2bGF0aW5pbmcgcG95dGF4dGkgcWF5c2kgc2hhaGFyIGJvJ2xnYW4/IiwgIlNhbWFycWFuZCIsIFsiQnV4b3JvIiwg"
    "IlhpdmEiLCAiUW8ncW9uIl1dLAogICAgWyJPJ3piZWtpc3RvbiBSZXNwdWJsaWthc2kgS29uc3RpdHV0c2l5YXNpIHFhYnVsIHFp"
    "bGluZ2FuIHNhbmE/IiwgIjgtZGVrYWJyIiwgWyIxLXNlbnRhYnIiLCAiMzEtYXZndXN0IiwgIjIxLW1hcnQiXV0sCiAgICBbIkph"
    "ZGlkY2hpbGlrIGhhcmFrYXRpbmluZyB5aXJpayBuYW1veWFuZGFzaSBraW0/IiwgIk1haG11ZHhvJ2phIEJlaGJ1ZGl5IiwgWyJK"
    "YWxvbGlkZGluIE1hbmd1YmVyZGkiLCAiQWJ1IFJheWhvbiBCZXJ1bml5IiwgIk1pcnpvIFVsdWcnYmVrIl1dLAogICAgWyJVbHVn"
    "J2JlayByYXNhZHhvbmFzaSBxYXlzaSBhc3JkYSBxdXJpbGdhbj8iLCAiWFYgYXNyIiwgWyJYSUkgYXNyIiwgWyJYVklJIGFzciJd"
    "LCAiWElYIGFzciJdWzBdID8gIlhWSUkgYXNyIiA6ICJYVklJIGFzciJdCiAgXSwKICAiR2VvZ3JhZml5YSI6IFsKICAgIFsiWWVy"
    "IHl1emlkYWdpIGVuZyBrYXR0YSBtYXRlcmlrIHFheXNpPyIsICJZZXZyb3NpeW8iLCBbIkFmcmlrYSIsICJTaGltb2xpeSBBbWVy"
    "aWthIiwgIkF2c3RyYWxpeWEiXV0sCiAgICBbIlllciBla3ZhdG9yaW5pbmcgdXp1bmxpZ2kgdGF4bWluYW4gcWFuY2hhPyIsICI0"
    "MCAwMDAga20iLCBbIjEwIDAwMCBrbSIsICIyNSAwMDAga20iLCAiNjAgMDAwIGttIl1dLAogICAgWyJPJ3piZWtpc3Rvbm5pbmcg"
    "ZW5nIHlpcmlrIGlra2kgZGFyeW9zaSBxYXlzaWxhcj8iLCAiQW11ZGFyeW8gdmEgU2lyZGFyeW8iLCBbIlphcmFmc2hvbiB2YSBD"
    "aGlyY2hpcSIsICJTdXJ4b25kYXJ5byB2YSBRYXNocWFkYXJ5byIsICJOYXJ5biB2YSBRb3JhZGFyeW8iXV0KICBdLAogICJJbmds"
    "aXogdGlsaSI6IFsKICAgIFsiQ2hvb3NlIHRoZSBjb3JyZWN0IGZvcm06ICdTaGUgX19fXyB0byBzY2hvb2wgZXZlcnkgZGF5Lici"
    "LCAiZ29lcyIsIFsiZ28iLCAiZ29pbmciLCAiZ29uZSJdXSwKICAgIFsiV2hpY2ggd29yZCBpcyBhIHN5bm9ueW0gb2YgJ2hhcHB5"
    "Jz8iLCAiam95ZnVsIiwgWyJhbmdyeSIsICJ0aXJlZCIsICJhZnJhaWQiXV0sCiAgICBbIldoYXQgaXMgdGhlIHBhc3Qgc2ltcGxl"
    "IGZvcm0gb2YgJ3dyaXRlJz8iLCAid3JvdGUiLCBbIndyaXRlZCIsICJ3cml0dGVuIiwgIndyaXRpbmciXV0sCiAgICBbIkNob29z"
    "ZSB0aGUgY29ycmVjdCBhcnRpY2xlOiAnSGUgYm91Z2h0IF9fXyBhcHBsZS4nIiwgImFuIiwgWyJhIiwgInRoZSIsICJubyBhcnRp"
    "Y2xlIl1dCiAgXSwKICAiUnVzIHRpbGkiOiBbCiAgICBbItCj0LrQsNC20LjRgtC1INGB0LvQvtCy0L4g0YEg0YfQtdGA0LXQtNGD"
    "0Y7RidC10LnRgdGPINCz0LvQsNGB0L3QvtC5INCyINC60L7RgNC90LU6IiwgItC30LDQs9C+0YDQsNGC0YwiLCBbItCz0L7RgNC9"
    "0YvQuSIsICLQs9C+0YDQtdCy0LDRgtGMIiwgItCz0L7RgNC40YHRgtGL0LkiXV0sCiAgICBbItCa0LDQutC+0Lkg0YfQu9C10L0g"
    "0L/RgNC10LTQu9C+0LbQtdC90LjRjyDQvtGC0LLQtdGH0LDQtdGCINC90LAg0LLQvtC/0YDQvtGB0YsgwqvQutGC0L4/INGH0YLQ"
    "vj/CuyIsICLQn9C+0LTQu9C10LbQsNGJ0LXQtSIsIFsi0KHQutCw0LfRg9C10LzQvtC1IiwgItCe0L/RgNC10LTQtdC70LXQvdC4"
    "0LUiLCAi0J7QsdGB0YLQvtGP0YLQtdC70YzRgdGC0LLQviJdXSwKICAgIFsi0JLRi9Cx0LXRgNC40YLQtSDRgdC70L7QstC+LCDQ"
    "siDQutC+0YLQvtGA0L7QvCDQv9C40YjQtdGC0YHRjyDCq9GMwrs6IiwgItC90L7Rh9GMIiwgWyLQstGA0LDRhyIsICLRgtC+0LLQ"
    "sNGA0LjRiSIsICLRjdGC0LDQtiJdXSwKICAgIFsi0JrQsNC60LDRjyDRh9Cw0YHRgtGMINGA0LXRh9C4INC+0LHQvtC30L3QsNGH"
    "0LDQtdGCINC/0YDQuNC30L3QsNC6INC/0YDQtdC00LzQtdGC0LA/IiwgItCY0LzRjyDQv9GA0LjQu9Cw0LPQsNGC0LXQu9GM0L3Q"
    "vtC1IiwgWyLQmNC80Y8g0YfQuNGB0LvQuNGC0LXQu9GM0L3QvtC1IiwgItCc0LXRgdGC0L7QuNC80LXQvdC40LUiLCAi0J3QsNGA"
    "0LXRh9C40LUiXV0KICBdLAogICJUZXhub2xvZ2l5YSI6IFsKICAgIFsiWW9nJ29jaG5pIHNpbGxpcWxhc2ggdWNodW4gcWF5c2kg"
    "YXNib2IgaXNobGF0aWxhZGk/IiwgIkppbHZpciBxb2cnb3ogKHNoa3Vya2EpIiwgWyJCb2xnJ2EiLCAiT21idXIiLCAiUWlzcWlj"
    "aCJdXSwKICAgIFsiRWxla3RyIGFzYm9ibGFyaWRhIGlzaGxhc2hkYSBiaXJpbmNoaSBuYXZiYXRkYSBuaW1hZ2EgcmlveWEgcWls"
    "aW5hZGk/IiwgIlRleG5pa2EgeGF2ZnNpemxpZ2kgcW9pZGFsYXJpZ2EiLCBbIklzaG5pIHRleiB0dWdhdGlzaGdhIiwgIkFzYm9i"
    "bmkgcWl6ZGlyaXNoZ2EiLCAiU2ltbmkgdG9ydGlzaGdhIl1dLAogICAgWyJUaWt1diBtYXNoaW5hc2lkYSBpcCB0YXJhbmdsaWdp"
    "bmkgcm9zdGxhc2ggbmltYWdhIHhpem1hdCBxaWxhZGk/IiwgIkNob2tuaW5nIGJpciB0ZWtpcyB2YSBtdXN0YWhrYW0gY2hpcWlz"
    "aGlnYSIsIFsiSWduYW5pIHNpbmRpcmlzaGdhIiwgIkdhemxhbWFuaSBrZXNpc2hnYSIsICJNb3Rvcm5pIG8nY2hpcmlzaGdhIl1d"
    "CiAgXSwKICAiTXVzaXFhIG1hZGFuaXlhdGkiOiBbCiAgICBbIk5vdGFuaW5nIGJhbGFuZGxpZ2kgdmEgbydybmluaSBrbydyc2F0"
    "dXZjaGkgYmVsZ2kgbmltYT8iLCAiS2FsaXQgKG1hc2FsYW4sIHNrcmlwa2Ega2FsaXRpKSIsIFsiUGF1emEiLCAiVGFrdCBjaGl6"
    "aWcnaSIsICJEaW5hbWlrIGJlbGdpIl1dLAogICAgWyJPJ3piZWsgbXVtdG96IG11c2lxYXNpZGFnaSBlbmcgeWlyaWsgdHVya3Vt"
    "IHFheXNpPyIsICJTaGFzaG1hcW9tIiwgWyJWYWxzIiwgIlNpbWZvbml5YSIsICJPcGVyYSJdXSwKICAgIFsiVG92dXNobmluZyBx"
    "YXR0aXEgeW9raSBtYXlpbiBpanJvIGV0aWxpc2hpbmkgYmlsZGlydXZjaGkgYmVsZ2lsYXI/IiwgIkRpbmFtaWsgYmVsZ2lsYXIg"
    "KHBpYW5vLCBmb3J0ZSkiLCBbIk1ldHJvbm9tIiwgIkFybWF0dXJhIiwgIlRyYW5zcG96aXRzaXlhIl1dCiAgXSwKICAiVGFzdmly"
    "aXkgc2FuJ2F0IHZhIGNoaXptYWNoaWxpayI6IFsKICAgIFsiQXNvc2l5IChiaXJsYW1jaGkpIHJhbmdsYXIgcWF5c2lsYXI/Iiwg"
    "IlFpemlsLCBzYXJpcSwga28nayIsIFsiWWFzaGlsLCBiaW5hZnNoYSwgemFyZydhbGRvcSIsICJPcSwgcW9yYSwga3VscmFuZyIs"
    "ICJQdXNodGksIGppZ2FycmFuZyJdXSwKICAgIFsiQnV5dW1uaW5nIGtvJ3JpbmFkaWdhbiBrb250dXIgY2hpemlnJ2kgcWFuZGF5"
    "IGNoaXppbGFkaT8iLCAiWWF4bGl0IGFzb3NpeSB5bydnJ29uIGNoaXppcSIsIFsiSW5naWNoa2Egc2h0cml4IGNoaXppcSIsICJO"
    "dXF0YWxpIGNoaXppcSIsICJUbydscWluc2ltb24gY2hpemlxIl1dLAogICAgWyJVem9xZGFnaSBuYXJzYWxhcm5pbmcga2ljaGlr"
    "IGtvJ3JpbmlzaGkgcWF5c2kgcW9udW5peWF0Z2EgYm9nJ2xpcT8iLCAiUGVyc3Bla3RpdmEiLCBbIlNpbW1ldHJpeWEiLCAiUHJv"
    "cG9yc2l5YSIsICJLb250cmFzdCJdXQogIF0sCiAgIkppc21vbml5IHRhcmJpeWEiOiBbCiAgICBbIk1hc2hnJ3Vsb3Qgb2xkaWRh"
    "biBjaGlnaWwgeW96ZGkgbWFzaHFsYXJpbmluZyBhc29zaXkgdmF6aWZhc2k/IiwgIk9yZ2FuaXptbmkgeXVrbGFtYWdhIHRheXlv"
    "cmxhc2ggdmEgamFyb2hhdG5pIG9sZGluaSBvbGlzaCIsIFsiVmFxdG5pIGNobyd6aXNoIiwgIkNoYXJjaG9xbmkga3VjaGF5dGly"
    "aXNoIiwgIlRvJ3BuaSBhbG1hc2h0aXJpc2giXV0sCiAgICBbIkZ1dGJvbGRhIGRhcnZvemFib24gamFyaW1hIG1heWRvbmkgaWNo"
    "aWRhIHRvJ3BuaSBxbydsIGJpbGFuIHVzaGxhc2hpIG11bWtpbm1pPyIsICJIYSwgdXNobGFzaGkgbXVta2luIiwgWyJZbydxIiwg"
    "IkZhcWF0IGJ1cmNoYWsgemFyYmFzaWRhIiwgIkZhcWF0IHBlbmFsdGlkYSJdXSwKICAgIFsiQ2hpZGFtbGlsaWtuaSByaXZvamxh"
    "bnRpcmlzaCB1Y2h1biBxYXlzaSBtYXNocSBzYW1hcmFsaXJvcT8iLCAiVXpvcSBtYXNvZmFnYSBiaXIgbWFyb21kYSB5dWd1cmlz"
    "aCIsIFsiNSBtZXRyZ2Egc2FrcmFzaCIsICIxIHNla3VuZGxpayBrdWNobGFuaXNoIiwgIkZhcWF0IGNobyd6aWxpc2giXV0KICBd"
    "LAogICJUYXJiaXlhIC8gSHVxdXEiOiBbCiAgICBbIk8nemJla2lzdG9uIFJlc3B1Ymxpa2FzaWRhIGRhdmxhdCBob2tpbWl5YXRp"
    "bmluZyBiaXJkYW4tYmlyIG1hbmJhaSBuaW1hPyIsICJYYWxxIiwgWyJWYXppcmxpa2xhciIsICJIb2tpbWxpa2xhciIsICJTdWQg"
    "b3JnYW5sYXJpIl1dLAogICAgWyJJbnNvbiBodXF1cWxhcmkgb2xpeSBxYWRyaXlhdCBzaWZhdGlkYSBxYXlzaSBodWpqYXRkYSBt"
    "dXN0YWhrYW1sYW5nYW4/IiwgIk8nemJla2lzdG9uIFJlc3B1Ymxpa2FzaSBLb25zdGl0dXRzaXlhc2lkYSIsIFsiTWVobmF0IGRh"
    "ZnRhcmlkYSIsICJLdW5kYWxpayBkYWZ0YXJkYSIsICJSZWtsYW1hZGEiXV0sCiAgICBbIkZ1cWFyb2xhcm5pbmcgbyd6IG1hamJ1"
    "cml5YXRsYXJpbmkgdmlqZG9uYW4gYmFqYXJpc2hpIG5pbWFuaSBtdXN0YWhrYW1sYXlkaT8iLCAiUW9udW4gdXN0dXZvcmxpZ2kg"
    "dmEgbyd6YXJvIGlzaG9uY2huaSIsIFsiSHVxdXFidXphcmxpa25pIiwgIkJlcGFydm9saWtuaSIsICJUYXJ0aWJzaXpsaWtuaSJd"
    "XQogIF0KfTsKCmNvbnN0IFBFREFHT0dZX1NUQU5EQVJEX0JBTksgPSBbCiAgWyJLYXNiIHN0YW5kYXJ0aSBibyd5aWNoYSBwZWRh"
    "Z29nbmluZyBhc29zaXkgdmF6aWZhbGFyaWRhbiBiaXJpIHFheXNpPyIsICJPJ3F1dmNoaWxhcm5pbmcgdGEnbGltIG5hdGlqYWxh"
    "cmluaSBhZG9sYXRsaSB2YSBtZXpvbmxpIGJhaG9sYXNoIiwgWyJGYXFhdCBkYXJzbGlrbmkgb3ZveiBjaGlxYXJpYiBvJ3FpYiBi"
    "ZXJpc2giLCAiT3RhLW9uYWxhciBiaWxhbiBhbG9xYSBxaWxtYXNsaWsiLCAiTydxdXZjaGlsYXJnYSBiaXIgeGlsIHNoYWJsb24g"
    "YmFobyBxbyd5aXNoIl1dLAogIFsiRm9ybWF0aXYgYmFob2xhc2huaW5nIGFzb3NpeSBtYXFzYWRpIG5pbWFkYW4gaWJvcmF0PyIs"
    "ICJPJ3F1diBqYXJheW9uaWRhIG8ncXV2Y2hpbmluZyBvJ3Npc2hpbmkga3V6YXRpc2ggdmEgbyd6IHZhcXRpZGEgeW8nbmFsdGly"
    "aXNoIiwgWyJGYXFhdCBjaG9yYWsgb3hpcmlkYSB5YWt1bml5IGJhaG8gcW8neWlzaCIsICJPJ3F1dmNoaWxhcm5pIGphem9sYXNo"
    "IiwgIkZhcWF0IGRhdm9tYXRuaSBiZWxnaWxhc2giXV0sCiAgWyJEaWZmZXJlbnNpYWwgeW9uZGFzaHV2IG5pbWE/IiwgIk8ncXV2"
    "Y2hpbGFybmluZyBxb2JpbGl5YXRpIHZhIHRheXlvcmdhcmxpayBkYXJhamFzaWdhIG1vcyB0b3BzaGlyaXFsYXIgYmVyaXNoIiwg"
    "WyJIYW1tYWdhIGJpciB4aWwgcWl5aW4gdmF6aWZhIGJlcmlzaCIsICJGYXFhdCBhJ2xvY2hpbGFyIGJpbGFuIGlzaGxhc2giLCAi"
    "TXVzdGFxaWwgaXNobGFybmkgYnV0dW5sYXkgYmVrb3IgcWlsaXNoIl1dLAogIFsiRGFycyB0YWhsaWxpIHZhIHJlZmxla3NpeWEg"
    "cGVkYWdvZ2dhIHFhbmRheSB5b3JkYW0gYmVyYWRpPyIsICJEYXJzIHNhbWFyYWRvcmxpZ2luaSBvc2hpcmlzaCB2YSBtZXRvZGlr"
    "IGthbWNoaWxpa2xhcm5pIGJhcnRhcmFmIGV0aXNoIiwgWyJGYXFhdCB2YXF0bmkgdG8nbGRpcmlzaCIsICJIaXNvYm90IHNvbmlu"
    "aSBrbydwYXl0aXJpc2giLCAiTydxdXZjaGlsYXJnYSB2YXppZmEgYmVybWFzbGlrIl1dLAogIFsiSW5rbHl1eml2IHRhJ2xpbSB0"
    "YW1veWlsaSBuaW1hbmkgYW5nbGF0YWRpPyIsICJIYXIgYmlyIGJvbGFnYSwganVtbGFkYW4gYWxvaGlkYSB0YSdsaW0gZWh0aXlv"
    "amlnYSBlZ2EgbydxdXZjaGlnYSB0ZW5nIGlta29uaXlhdCB5YXJhdGlzaCIsIFsiRmFxYXQgbWF4c3VzIHNpbmZsYXIgb2NoaXNo"
    "IiwgIlphaWYgbydxdXZjaGlsYXJuaSBhanJhdGlzaCIsICJCYWhvbGFzaG5pIGJla29yIHFpbGlzaCJdXSwKICBbIlBlZGFnb2dp"
    "ayBldGlrYSBtZSd5b3JsYXJpZ2Ega28ncmEgbydxaXR1dmNoaSBvJ3F1dmNoaSBiaWxhbiBxYW5kYXkgbXVsb3FvdCBxaWxpc2hp"
    "IGxvemltPyIsICJIdXJtYXQsIGFkb2xhdCB2YSB4YXlyaXhvaGxpayBhc29zaWRhIiwgWyJLZXNraW4gdmEgdGFoZGlkbGkgb2hh"
    "bmdkYSIsICJCZXBhcnZvIG11bm9zYWJhdGRhIiwgIkZhcWF0IHNoaWtveWF0IG9ycWFsaSJdXSwKICBbIlJhcWFtbGkgdGEnbGlt"
    "IHZvc2l0YWxhcmlkYW4gZGFyc2RhIG9xaWxvbmEgZm95ZGFsYW5pc2ggbmltYWdhIHhpem1hdCBxaWxhZGk/IiwgIkRhcnNuaW5n"
    "IGtvJ3JnYXptYWxpbGlnaSB2YSBvJ3F1dmNoaWxhciBmYW9sbGlnaW5pIG9zaGlyaXNoZ2EiLCBbIk8ncWl0dXZjaGluaSBkYXJz"
    "ZGFuIGNoZXRsYXNodGlyaXNoZ2EiLCAiRGFycyBtYXFzYWRpbmkgdW51dGlzaGdhIiwgIlZhcXRuaSBiZXNhbWFyIHNhcmZsYXNo"
    "Z2EiXV0sCiAgWyJLcml0ZXJpYWwgKG1lem9ubGkpIGJhaG9sYXNobmluZyB1c3R1bmxpZ2kgbmltYWRhPyIsICJCYWhvIHNoYWZm"
    "b2YsIGFuaXEgbWV6b25sYXJnYSBhc29zbGFuYWRpIHZhIG8ncXV2Y2hpZ2EgdHVzaHVuYXJsaSBibydsYWRpIiwgWyJCYWhvIHRh"
    "c29kaWZpeSBxbyd5aWxhZGkiLCAiRmFxYXQgbydxaXR1dmNoaSBrYXlmaXlhdGlnYSBib2cnbGlxIiwgIk1lem9ubGFyIHNpciBz"
    "YXFsYW5hZGkiXV0sCiAgWyJPdGEtb25hbGFyIGJpbGFuIHNhbWFyYWxpIGhhbWtvcmxpa25pbmcgZW5nIHRvJ2cncmkgc2hha2xp"
    "IHFheXNpPyIsICJPJ3phcm8gaHVybWF0LCBtdW50YXphbSBmaWtyIGFsbWFzaGlzaCB2YSBib2xhIHJpdm9qaW5pIGJpcmdhIHFv"
    "J2xsYWItcXV2dmF0bGFzaCIsIFsiRmFxYXQgbXVhbW1vIGNoaXFxYW5kYSB4YWJhciBiZXJpc2giLCAiT3RhLW9uYW5pIGF5Ymxh"
    "c2giLCAiQWxvcWFuaSB1emlzaCJdXSwKICBbIkJsdW0gdGFrc29ub21peWFzaW5pbmcgeXVxb3JpIGRhcmFqYWxpIGZpa3JsYXNo"
    "IGtvJ25pa21hbGFyaSBxYXlzaWxhcj8iLCAiVGFobGlsIHFpbGlzaCwgYmFob2xhc2ggdmEgeWFyYXRpc2giLCBbIkZhcWF0IHlv"
    "ZGxhc2giLCAiRmFxYXQga28nY2hpcmliIHlvemlzaCIsICJQYXNzaXYgdGluZ2xhc2giXV0KXTsKCi8vIERldGVybWluaXN0aWMg"
    "c2VlZGVkIFBSTkcgc28gZXZlcnkgdXNlciBnZXRzIHVuaXF1ZSBub24tcmVwZWF0aW5nIHNldHMKZnVuY3Rpb24gaGFzaFN0cmlu"
    "ZyhzdHIpIHsKICBsZXQgaCA9IDIxNjYxMzYyNjEgPj4+IDA7CiAgZm9yIChsZXQgaSA9IDA7IGkgPCBzdHIubGVuZ3RoOyBpKysp"
    "IHsKICAgIGggXj0gc3RyLmNoYXJDb2RlQXQoaSk7CiAgICBoID0gTWF0aC5pbXVsKGgsIDE2Nzc3NjE5KTsKICB9CiAgcmV0dXJu"
    "IGggPj4+IDA7Cn0KZnVuY3Rpb24gbXVsYmVycnkzMihhKSB7CiAgcmV0dXJuIGZ1bmN0aW9uKCkgewogICAgbGV0IHQgPSBhICs9"
    "IDB4NkQyQjc5RjU7CiAgICB0ID0gTWF0aC5pbXVsKHQgXiAodCA+Pj4gMTUpLCB0IHwgMSk7CiAgICB0IF49IHQgKyBNYXRoLmlt"
    "dWwodCBeICh0ID4+PiA3KSwgdCB8IDYxKTsKICAgIHJldHVybiAoKHQgXiAodCA+Pj4gMTQpKSA+Pj4gMCkgLyA0Mjk0OTY3Mjk2"
    "OwogIH07Cn0KZnVuY3Rpb24gc2h1ZmZsZVNlZWRlZChhcnIsIHJuZykgewogIGNvbnN0IGEgPSBhcnIuc2xpY2UoKTsKICBmb3Ig"
    "KGxldCBpID0gYS5sZW5ndGggLSAxOyBpID4gMDsgaS0tKSB7CiAgICBjb25zdCBqID0gTWF0aC5mbG9vcihybmcoKSAqIChpICsg"
    "MSkpOwogICAgW2FbaV0sIGFbal1dID0gW2Fbal0sIGFbaV1dOwogIH0KICByZXR1cm4gYTsKfQoKLy8gRml4IFRhcml4IGVudHJ5"
    "IGNsZWFubHkKQ09SRV9CQU5LWyJUYXJpeCJdWzNdID0gWyJVbHVnJ2JlayByYXNhZHhvbmFzaSBxYXlzaSBhc3JkYSBxdXJpbGdh"
    "bj8iLCAiWFYgYXNyIiwgWyJYSUkgYXNyIiwgIlhWSUkgYXNyIiwgIlhJWCBhc3IiXV07CgpsZXQgY3VycmVudFVzZXIgPSBKU09O"
    "LnBhcnNlKGxvY2FsU3RvcmFnZS5nZXRJdGVtKCJrYXJtYW5hX3RlYWNoZXJfdXNlciIpIHx8ICJudWxsIik7CmxldCBjdXJyZW50"
    "VGVzdCA9IG51bGw7CmxldCB0aW1lckludGVydmFsID0gbnVsbDsKCmZ1bmN0aW9uIGluaXQoKSB7CiAgY29uc3Qgc2Nob29sU2Vs"
    "ID0gZG9jdW1lbnQuZ2V0RWxlbWVudEJ5SWQoInJlZ1NjaG9vbCIpOwogIFNDSE9PTFMuZm9yRWFjaChzID0+IHNjaG9vbFNlbC5p"
    "bm5lckhUTUwgKz0gYDxvcHRpb24gdmFsdWU9IiR7c30iPiR7c308L29wdGlvbj5gKTsKICBjb25zdCBzdWJqU2VsID0gZG9jdW1l"
    "bnQuZ2V0RWxlbWVudEJ5SWQoInJlZ1N1YmplY3QiKTsKICBjb25zdCBzd1NlbCA9IGRvY3VtZW50LmdldEVsZW1lbnRCeUlkKCJz"
    "dWJqZWN0U3dpdGNoZXIiKTsKICBTVUJKRUNUUy5mb3JFYWNoKHMgPT4gewogICAgc3VialNlbC5pbm5lckhUTUwgKz0gYDxvcHRp"
    "b24gdmFsdWU9IiR7c30iPiR7c308L29wdGlvbj5gOwogICAgc3dTZWwuaW5uZXJIVE1MICs9IGA8b3B0aW9uIHZhbHVlPSIke3N9"
    "Ij4ke3N9PC9vcHRpb24+YDsKICB9KTsKCiAgLy8gVHJ5IGxpdmUgQVBJIGZldGNoIGlmIHNlcnZlZCBieSBib3QKICBmZXRjaCgi"
    "L2FwaS9hdHRlc3RhdGlvbi1kYXRhIikudGhlbihyID0+IHIub2sgPyByLmpzb24oKSA6IG51bGwpLnRoZW4oZCA9PiB7CiAgICBp"
    "ZiAoZCAmJiBkLnNjaG9vbHMgJiYgZC5oaWdoX3Njb3JlcnMpIEFUVF9EQVRBID0gZDsKICB9KS5jYXRjaCgoKSA9PiB7fSk7Cgog"
    "IGlmIChjdXJyZW50VXNlcikgewogICAgc2hvd0hvbWUoKTsKICB9IGVsc2UgewogICAgZG9jdW1lbnQuZ2V0RWxlbWVudEJ5SWQo"
    "InJlZ1ZpZXciKS5jbGFzc0xpc3QucmVtb3ZlKCJoaWRkZW4iKTsKICB9Cn0KCmZ1bmN0aW9uIHNob3dSZWdNb2RhbChwcmVmaWxs"
    "KSB7CiAgZG9jdW1lbnQuZ2V0RWxlbWVudEJ5SWQoImhvbWVWaWV3IikuY2xhc3NMaXN0LmFkZCgiaGlkZGVuIik7CiAgZG9jdW1l"
    "bnQuZ2V0RWxlbWVudEJ5SWQoInJlc3VsdHMyMDI2VmlldyIpLmNsYXNzTGlzdC5hZGQoImhpZGRlbiIpOwogIGRvY3VtZW50Lmdl"
    "dEVsZW1lbnRCeUlkKCJxdWl6VmlldyIpLmNsYXNzTGlzdC5hZGQoImhpZGRlbiIpOwogIGRvY3VtZW50LmdldEVsZW1lbnRCeUlk"
    "KCJzdW1tYXJ5VmlldyIpLmNsYXNzTGlzdC5hZGQoImhpZGRlbiIpOwogIGRvY3VtZW50LmdldEVsZW1lbnRCeUlkKCJyZWdWaWV3"
    "IikuY2xhc3NMaXN0LnJlbW92ZSgiaGlkZGVuIik7CiAgaWYgKHByZWZpbGwgJiYgY3VycmVudFVzZXIpIHsKICAgIGRvY3VtZW50"
    "LmdldEVsZW1lbnRCeUlkKCJyZWdOYW1lIikudmFsdWUgPSBjdXJyZW50VXNlci5mdWxsX25hbWU7CiAgICBkb2N1bWVudC5nZXRF"
    "bGVtZW50QnlJZCgicmVnU2Nob29sIikudmFsdWUgPSBjdXJyZW50VXNlci5zY2hvb2w7CiAgICBkb2N1bWVudC5nZXRFbGVtZW50"
    "QnlJZCgicmVnU3ViamVjdCIpLnZhbHVlID0gY3VycmVudFVzZXIuc3ViamVjdDsKICAgIGRvY3VtZW50LmdldEVsZW1lbnRCeUlk"
    "KCJyZWdDYXRlZ29yeSIpLnZhbHVlID0gY3VycmVudFVzZXIuY2F0ZWdvcnkgfHwgIk11dGF4YXNzaXMiOwogIH0KfQoKZnVuY3Rp"
    "b24gc3VibWl0UmVnaXN0cmF0aW9uKGUpIHsKICBlLnByZXZlbnREZWZhdWx0KCk7CiAgY29uc3QgZnVsbF9uYW1lID0gZG9jdW1l"
    "bnQuZ2V0RWxlbWVudEJ5SWQoInJlZ05hbWUiKS52YWx1ZS50cmltKCk7CiAgY29uc3Qgc2Nob29sID0gZG9jdW1lbnQuZ2V0RWxl"
    "bWVudEJ5SWQoInJlZ1NjaG9vbCIpLnZhbHVlOwogIGNvbnN0IHN1YmplY3QgPSBkb2N1bWVudC5nZXRFbGVtZW50QnlJZCgicmVn"
    "U3ViamVjdCIpLnZhbHVlOwogIGNvbnN0IGNhdGVnb3J5ID0gZG9jdW1lbnQuZ2V0RWxlbWVudEJ5SWQoInJlZ0NhdGVnb3J5Iiku"
    "dmFsdWU7CiAgY29uc3QgdGdVaWQgPSAod2luZG93LlRlbGVncmFtICYmIFRlbGVncmFtLldlYkFwcCAmJiBUZWxlZ3JhbS5XZWJB"
    "cHAuaW5pdERhdGFVbnNhZmUgJiYgVGVsZWdyYW0uV2ViQXBwLmluaXREYXRhVW5zYWZlLnVzZXIpCiAgICA/IFRlbGVncmFtLldl"
    "YkFwcC5pbml0RGF0YVVuc2FmZS51c2VyLmlkIDogbnVsbDsKICBjb25zdCB1c2VyX2lkID0gdGdVaWQgfHwgKGN1cnJlbnRVc2Vy"
    "ICYmIGN1cnJlbnRVc2VyLnVzZXJfaWQpIHx8IChoYXNoU3RyaW5nKGZ1bGxfbmFtZSArICJ8IiArIHNjaG9vbCkgJSA5MDAwMDAw"
    "MDAgKyAxMDAwMDAwMDApOwoKICBjdXJyZW50VXNlciA9IHsgdXNlcl9pZCwgZnVsbF9uYW1lLCBzY2hvb2wsIHN1YmplY3QsIGNh"
    "dGVnb3J5LCByb2xlOiAib3FpdHV2Y2hpIiB9OwogIGxvY2FsU3RvcmFnZS5zZXRJdGVtKCJrYXJtYW5hX3RlYWNoZXJfdXNlciIs"
    "IEpTT04uc3RyaW5naWZ5KGN1cnJlbnRVc2VyKSk7CgogIGZldGNoKCIvYXBpL3JlZ2lzdGVyIiwgewogICAgbWV0aG9kOiAiUE9T"
    "VCIsCiAgICBoZWFkZXJzOiB7ICJDb250ZW50LVR5cGUiOiAiYXBwbGljYXRpb24vanNvbiIgfSwKICAgIGJvZHk6IEpTT04uc3Ry"
    "aW5naWZ5KGN1cnJlbnRVc2VyKQogIH0pLmNhdGNoKCgpID0+IHt9KTsKCiAgc2hvd0hvbWUoKTsKfQoKZnVuY3Rpb24gdXBkYXRl"
    "U3ViamVjdE1ldGEoKSB7CiAgY29uc3QgcyA9IGN1cnJlbnRVc2VyLnN1YmplY3Q7CiAgY29uc3QgaXNIZWF2eSA9IEhFQVZZX1NV"
    "QkpFQ1RTLmhhcyhzKTsKICBjb25zdCBwZXJRID0gaXNIZWF2eSA/IDMgOiAyOwogIGRvY3VtZW50LmdldEVsZW1lbnRCeUlkKCJh"
    "Y3RpdmVTdWJqZWN0TGFiZWwiKS50ZXh0Q29udGVudCA9IHM7CiAgZG9jdW1lbnQuZ2V0RWxlbWVudEJ5SWQoInN1YmplY3RTd2l0"
    "Y2hlciIpLnZhbHVlID0gczsKICBkb2N1bWVudC5nZXRFbGVtZW50QnlJZCgiYWN0aXZlVGltZVJ1bGUiKS5pbm5lckhUTUwgPSBg"
    "T2cnaXIgZmFuIG1lJ3lvcmk6IGhhciBiaXIgc2F2b2xnYSA8c3Ryb25nPiR7cGVyUX0gZGFxaXFhPC9zdHJvbmc+ICgke2lzSGVh"
    "dnkgPyAiYW5pcS90ZXhuaWsgZmFuIiA6ICJndW1hbml0YXIvYW1hbGl5IGZhbiJ9KWA7CiAgZG9jdW1lbnQuZ2V0RWxlbWVudEJ5"
    "SWQoImF0dFRpbWVUYWciKS50ZXh0Q29udGVudCA9IGBWYXF0OiAkezQwICogcGVyUX0gZGFxICgke3BlclF9IGRhcS9zYXZvbClg"
    "Owp9CgpmdW5jdGlvbiBjaGFuZ2VTdWJqZWN0KG5ld1N1YmopIHsKICBjdXJyZW50VXNlci5zdWJqZWN0ID0gbmV3U3ViajsKICBs"
    "b2NhbFN0b3JhZ2Uuc2V0SXRlbSgia2FybWFuYV90ZWFjaGVyX3VzZXIiLCBKU09OLnN0cmluZ2lmeShjdXJyZW50VXNlcikpOwog"
    "IHVwZGF0ZVN1YmplY3RNZXRhKCk7Cn0KCmZ1bmN0aW9uIHNob3dIb21lKCkgewogIGNsZWFySW50ZXJ2YWwodGltZXJJbnRlcnZh"
    "bCk7CiAgZG9jdW1lbnQuZ2V0RWxlbWVudEJ5SWQoInJlZ1ZpZXciKS5jbGFzc0xpc3QuYWRkKCJoaWRkZW4iKTsKICBkb2N1bWVu"
    "dC5nZXRFbGVtZW50QnlJZCgicXVpelZpZXciKS5jbGFzc0xpc3QuYWRkKCJoaWRkZW4iKTsKICBkb2N1bWVudC5nZXRFbGVtZW50"
    "QnlJZCgic3VtbWFyeVZpZXciKS5jbGFzc0xpc3QuYWRkKCJoaWRkZW4iKTsKICBkb2N1bWVudC5nZXRFbGVtZW50QnlJZCgicmVz"
    "dWx0czIwMjZWaWV3IikuY2xhc3NMaXN0LmFkZCgiaGlkZGVuIik7CiAgZG9jdW1lbnQuZ2V0RWxlbWVudEJ5SWQoImhvbWVWaWV3"
    "IikuY2xhc3NMaXN0LnJlbW92ZSgiaGlkZGVuIik7CgogIGRvY3VtZW50LmdldEVsZW1lbnRCeUlkKCJ1c2VyUGlsbCIpLmNsYXNz"
    "TGlzdC5yZW1vdmUoImhpZGRlbiIpOwogIGRvY3VtZW50LmdldEVsZW1lbnRCeUlkKCJ1c2VyTGFiZWwiKS50ZXh0Q29udGVudCA9"
    "IGAke2N1cnJlbnRVc2VyLmZ1bGxfbmFtZX0g4oCiICR7Y3VycmVudFVzZXIuc2Nob29sfWA7CiAgdXBkYXRlU3ViamVjdE1ldGEo"
    "KTsKICByZW5kZXJIaXN0b3J5KCk7Cn0KCmZ1bmN0aW9uIGdvSG9tZSgpIHsgc2hvd0hvbWUoKTsgfQoKZnVuY3Rpb24gYnVpbGRV"
    "bmlxdWVRdWVzdGlvbnMobW9kZSwgc3ViamVjdCkgewogIGNvbnN0IGF0dGVtcHRLZXkgPSBgYXR0X2NudF8ke2N1cnJlbnRVc2Vy"
    "LnVzZXJfaWR9XyR7bW9kZX1fJHtzdWJqZWN0fWA7CiAgY29uc3QgYXR0ZW1wdE5vID0gcGFyc2VJbnQobG9jYWxTdG9yYWdlLmdl"
    "dEl0ZW0oYXR0ZW1wdEtleSkgfHwgIjAiLCAxMCkgKyAxOwogIGxvY2FsU3RvcmFnZS5zZXRJdGVtKGF0dGVtcHRLZXksIFN0cmlu"
    "ZyhhdHRlbXB0Tm8pKTsKCiAgY29uc3Qgc2VlZCA9IGhhc2hTdHJpbmcoYCR7Y3VycmVudFVzZXIudXNlcl9pZH18JHtjdXJyZW50"
    "VXNlci5mdWxsX25hbWV9fCR7bW9kZX18JHtzdWJqZWN0fXwke2F0dGVtcHROb318JHtEYXRlLm5vdygpICUgMTAwMDB9YCk7CiAg"
    "Y29uc3Qgcm5nID0gbXVsYmVycnkzMihzZWVkKTsKICBjb25zdCB2VGFnID0gYFYkeyhzZWVkICUgODk5KSArIDEwMH1gOwoKICBj"
    "b25zdCBwb29sID0gQ09SRV9CQU5LW3N1YmplY3RdIHx8IENPUkVfQkFOS1siTWF0ZW1hdGlrYSJdOwogIGNvbnN0IG1ha2VJdGVt"
    "ID0gKGJsb2NrTGFiZWwsIGlkeCwgcmF3LCB3ZWlnaHQsIHFUeXBlID0gImNsb3NlZCIpID0+IHsKICAgIGNvbnN0IFtxQmFzZSwg"
    "Y29ycmVjdFRleHQsIHdyb25nc10gPSByYXc7CiAgICBjb25zdCBvcHRzUmF3ID0gc2h1ZmZsZVNlZWRlZChbCiAgICAgIHsgdGV4"
    "dDogY29ycmVjdFRleHQsIG9rOiB0cnVlIH0sCiAgICAgIC4uLndyb25ncy5tYXAodyA9PiAoeyB0ZXh0OiB3LCBvazogZmFsc2Ug"
    "fSkpCiAgICBdLCBybmcpOwogICAgY29uc3QgdmFyaWFudE51bSA9ICgoc2VlZCArIGlkeCAqIDE3KSAlIDkwKSArIDEwOwogICAg"
    "Y29uc3QgcHJlZml4ID0gaWR4ID49IHBvb2wubGVuZ3RoID8gYFske3ZUYWd9LSR7dmFyaWFudE51bX1dIGAgOiAiIjsKICAgIHJl"
    "dHVybiB7CiAgICAgIGJsb2NrOiBibG9ja0xhYmVsLAogICAgICBxVHlwZSwKICAgICAgd2VpZ2h0LAogICAgICB0ZXh0OiBgJHtw"
    "cmVmaXh9JHtxQmFzZX1gLAogICAgICBvcHRpb25zOiBvcHRzUmF3Lm1hcChvID0+IG8udGV4dCksCiAgICAgIGNvcnJlY3RJZHg6"
    "IG9wdHNSYXcuZmluZEluZGV4KG8gPT4gby5vayksCiAgICAgIHVzZXJJZHg6IG51bGwsCiAgICAgIG9wZW5BbnN3ZXI6ICIiCiAg"
    "ICB9OwogIH07CgogIGNvbnN0IHF1ZXN0aW9ucyA9IFtdOwogIGlmIChtb2RlID09PSAiYXR0ZXN0YXRpb24iKSB7CiAgICAvLyAz"
    "NSBtdXRheGFzc2lzbGlrICsgNSBrYXNiIHN0YW5kYXJ0aSA9IDQwIHNhdm9sIMOXIDIuNSBiYWxsID0gMTAwIGJhbGwKICAgIGZv"
    "ciAobGV0IGkgPSAwOyBpIDwgMzU7IGkrKykgewogICAgICBxdWVzdGlvbnMucHVzaChtYWtlSXRlbSgiTXV0YXhhc3Npc2xpayBm"
    "YW5pICgzNSB0YSkiLCBpLCBwb29sW2kgJSBwb29sLmxlbmd0aF0sIDIuNSkpOwogICAgfQogICAgY29uc3QgcGVkU2h1ZiA9IHNo"
    "dWZmbGVTZWVkZWQoUEVEQUdPR1lfU1RBTkRBUkRfQkFOSywgcm5nKTsKICAgIGZvciAobGV0IGkgPSAwOyBpIDwgNTsgaSsrKSB7"
    "CiAgICAgIHF1ZXN0aW9ucy5wdXNoKG1ha2VJdGVtKCJLYXNiIHN0YW5kYXJ0aSAoNSB0YSkiLCBpLCBwZWRTaHVmW2kgJSBwZWRT"
    "aHVmLmxlbmd0aF0sIDIuNSkpOwogICAgfQogIH0gZWxzZSBpZiAobW9kZSA9PT0gIm1pbGxpeV9zZXJ0IiB8fCBtb2RlID09PSAi"
    "eGFscWFyb19zZXJ0IikgewogICAgY29uc3QgbGFiZWwgPSBtb2RlID09PSAibWlsbGl5X3NlcnQiID8gIk1pbGxpeSBzZXJ0aWZp"
    "a2F0IiA6ICJYYWxxYXJvIHNlcnRpZmlrYXQiOwogICAgLy8gMzUgeW9waXEgKyA5IG9jaGlxIChhL2IpICsgMSBrYXR0YSA0NS10"
    "b3BzaGlyaXEgPSA0NSB0YQogICAgZm9yIChsZXQgaSA9IDA7IGkgPCAzNTsgaSsrKSB7CiAgICAgIHF1ZXN0aW9ucy5wdXNoKG1h"
    "a2VJdGVtKGAke2xhYmVsfSDigJQgWW9waXEgdGVzdCAoMeKAkzM1KWAsIGksIHBvb2xbaSAlIHBvb2wubGVuZ3RoXSwgMi4wKSk7"
    "CiAgICB9CiAgICBmb3IgKGxldCBpID0gMDsgaSA8IDk7IGkrKykgewogICAgICBjb25zdCBxID0gbWFrZUl0ZW0oYCR7bGFiZWx9"
    "IOKAlCBPY2hpcSB0b3BzaGlyaXEgKGEvYiBxaXNtbGksICR7MzYgKyBpfS1zYXZvbClgLCBpICsgMzUsIHBvb2xbKGkgKyAyKSAl"
    "IHBvb2wubGVuZ3RoXSwgMi41LCAib3BlbiIpOwogICAgICBxLnRleHQgPSBgJHtxLnRleHR9IChhKSBBc29zaXkgcW9pZGEveWVj"
    "aGltbmkgeW96aW5nOyAoYikgUWlzcWEgaXpvaCBiZXJpbmcuYDsKICAgICAgcXVlc3Rpb25zLnB1c2gocSk7CiAgICB9CiAgICBj"
    "b25zdCBiaWcgPSBtYWtlSXRlbShgJHtsYWJlbH0g4oCUIDQ1LXRvcHNoaXJpcSAoS2F0dGEga29tcGxla3MgdmF6aWZhKWAsIDQ0"
    "LCBwb29sWzBdLCA3LjUsICJvcGVuIik7CiAgICBiaWcudGV4dCA9IGAke3N1YmplY3R9IGZhbmkgYm8neWljaGEga29tcGxla3Mg"
    "dG9wc2hpcmlxICgke3ZUYWd9KTogbWF2enVnYSBkb2lyIGFtYWxpeSBtdWFtbW9uaSB0YWhsaWwgcWlsaW5nLCB5ZWNoaW0gYm9z"
    "cWljaGxhcmluaSB5b3ppbmcgdmEgeHVsb3NhIGNoaXFhcmluZy5gOwogICAgcXVlc3Rpb25zLnB1c2goYmlnKTsKICB9IGVsc2Ug"
    "aWYgKG1vZGUgPT09ICJrYXNiaXlfc2VydCIpIHsKICAgIC8vIDQwIG11dGF4YXNzaXNsaWsgKyAxMCBwZWRhZ29naWsgbWFob3Jh"
    "dCA9IDUwIHRhCiAgICBmb3IgKGxldCBpID0gMDsgaSA8IDQwOyBpKyspIHsKICAgICAgcXVlc3Rpb25zLnB1c2gobWFrZUl0ZW0o"
    "Ik11dGF4YXNzaXNsaWsgZmFuaSAoNDAgdGEpIiwgaSwgcG9vbFtpICUgcG9vbC5sZW5ndGhdLCAyLjApKTsKICAgIH0KICAgIGNv"
    "bnN0IHBlZFNodWYgPSBzaHVmZmxlU2VlZGVkKFBFREFHT0dZX1NUQU5EQVJEX0JBTkssIHJuZyk7CiAgICBmb3IgKGxldCBpID0g"
    "MDsgaSA8IDEwOyBpKyspIHsKICAgICAgcXVlc3Rpb25zLnB1c2gobWFrZUl0ZW0oIlBlZGFnb2dpayBtYWhvcmF0ICgxMCB0YSki"
    "LCBpLCBwZWRTaHVmW2kgJSBwZWRTaHVmLmxlbmd0aF0sIDIuMCkpOwogICAgfQogIH0KICByZXR1cm4gcXVlc3Rpb25zOwp9Cgpm"
    "dW5jdGlvbiBzdGFydFRlc3QobW9kZSkgewogIGNvbnN0IHN1YmplY3QgPSBjdXJyZW50VXNlci5zdWJqZWN0OwogIGNvbnN0IGlz"
    "SGVhdnkgPSBIRUFWWV9TVUJKRUNUUy5oYXMoc3ViamVjdCk7CiAgY29uc3QgcGVyUU1pbiA9IGlzSGVhdnkgPyAzIDogMjsKICBj"
    "b25zdCB0aXRsZXMgPSB7CiAgICBhdHRlc3RhdGlvbjogYFBlZGFnb2dsYXIgYXR0ZXN0YXRzaXlhc2kg4oCUICR7c3ViamVjdH1g"
    "LAogICAgbWlsbGl5X3NlcnQ6IGBNaWxsaXkgc2VydGlmaWthdCB0ZXN0IHNpbm92aSDigJQgJHtzdWJqZWN0fWAsCiAgICB4YWxx"
    "YXJvX3NlcnQ6IGBYYWxxYXJvIHNlcnRpZmlrYXQgdGVzdCBzaW5vdmkg4oCUICR7c3ViamVjdH1gLAogICAga2FzYml5X3NlcnQ6"
    "IGBLYXNiaXkgc2VydGlmaWthdCBpbXRpaG9uaSDigJQgJHtzdWJqZWN0fWAKICB9OwogIGNvbnN0IHF1ZXN0aW9ucyA9IGJ1aWxk"
    "VW5pcXVlUXVlc3Rpb25zKG1vZGUsIHN1YmplY3QpOwogIGxldCB0b3RhbFNlYyA9IDA7CiAgaWYgKG1vZGUgPT09ICJhdHRlc3Rh"
    "dGlvbiIpIHRvdGFsU2VjID0gcXVlc3Rpb25zLmxlbmd0aCAqIHBlclFNaW4gKiA2MDsKICBlbHNlIGlmIChtb2RlID09PSAibWls"
    "bGl5X3NlcnQiIHx8IG1vZGUgPT09ICJ4YWxxYXJvX3NlcnQiKSB0b3RhbFNlYyA9IDE4MCAqIDYwOwogIGVsc2UgaWYgKG1vZGUg"
    "PT09ICJrYXNiaXlfc2VydCIpIHRvdGFsU2VjID0gOTAgKiA2MDsKCiAgY3VycmVudFRlc3QgPSB7CiAgICBtb2RlLAogICAgdGl0"
    "bGU6IHRpdGxlc1ttb2RlXSwKICAgIHN1YmplY3QsCiAgICBxdWVzdGlvbnMsCiAgICBpbmRleDogMCwKICAgIHRvdGFsU2VjLAog"
    "ICAgcmVtYWluaW5nU2VjOiB0b3RhbFNlYywKICAgIHN0YXJ0ZWRBdDogRGF0ZS5ub3coKQogIH07CgogIGRvY3VtZW50LmdldEVs"
    "ZW1lbnRCeUlkKCJob21lVmlldyIpLmNsYXNzTGlzdC5hZGQoImhpZGRlbiIpOwogIGRvY3VtZW50LmdldEVsZW1lbnRCeUlkKCJz"
    "dW1tYXJ5VmlldyIpLmNsYXNzTGlzdC5hZGQoImhpZGRlbiIpOwogIGRvY3VtZW50LmdldEVsZW1lbnRCeUlkKCJyZXN1bHRzMjAy"
    "NlZpZXciKS5jbGFzc0xpc3QuYWRkKCJoaWRkZW4iKTsKICBkb2N1bWVudC5nZXRFbGVtZW50QnlJZCgicXVpelZpZXciKS5jbGFz"
    "c0xpc3QucmVtb3ZlKCJoaWRkZW4iKTsKCiAgZG9jdW1lbnQuZ2V0RWxlbWVudEJ5SWQoInF1aXpUaXRsZSIpLnRleHRDb250ZW50"
    "ID0gY3VycmVudFRlc3QudGl0bGU7CiAgZG9jdW1lbnQuZ2V0RWxlbWVudEJ5SWQoInF1aXpTdWIiKS50ZXh0Q29udGVudCA9IGAk"
    "e2N1cnJlbnRVc2VyLmZ1bGxfbmFtZX0g4oCiICR7Y3VycmVudFVzZXIuc2Nob29sfSDigKIgSmFtaSAke3F1ZXN0aW9ucy5sZW5n"
    "dGh9IHRhIHNhdm9sYDsKICByZW5kZXJRdWVzdGlvbigpOwogIHJlbmRlclBhbGV0dGUoKTsKICBzdGFydFRpbWVyKCk7Cn0KCmZ1"
    "bmN0aW9uIHN0YXJ0VGltZXIoKSB7CiAgY2xlYXJJbnRlcnZhbCh0aW1lckludGVydmFsKTsKICBjb25zdCBlbCA9IGRvY3VtZW50"
    "LmdldEVsZW1lbnRCeUlkKCJxdWl6VGltZXIiKTsKICBjb25zdCBkcmF3ID0gKCkgPT4gewogICAgY29uc3QgbSA9IE1hdGguZmxv"
    "b3IoY3VycmVudFRlc3QucmVtYWluaW5nU2VjIC8gNjApOwogICAgY29uc3QgcyA9IGN1cnJlbnRUZXN0LnJlbWFpbmluZ1NlYyAl"
    "IDYwOwogICAgY29uc3QgaCA9IE1hdGguZmxvb3IobSAvIDYwKTsKICAgIGNvbnN0IG1tID0gbSAlIDYwOwogICAgZWwudGV4dENv"
    "bnRlbnQgPSBoID4gMAogICAgICA/IGAke1N0cmluZyhoKS5wYWRTdGFydCgyLCcwJyl9OiR7U3RyaW5nKG1tKS5wYWRTdGFydCgy"
    "LCcwJyl9OiR7U3RyaW5nKHMpLnBhZFN0YXJ0KDIsJzAnKX1gCiAgICAgIDogYCR7U3RyaW5nKG0pLnBhZFN0YXJ0KDIsJzAnKX06"
    "JHtTdHJpbmcocykucGFkU3RhcnQoMiwnMCcpfWA7CiAgICBlbC5jbGFzc0xpc3QudG9nZ2xlKCJsb3ciLCBjdXJyZW50VGVzdC5y"
    "ZW1haW5pbmdTZWMgPD0gMzAwKTsKICB9OwogIGRyYXcoKTsKICB0aW1lckludGVydmFsID0gc2V0SW50ZXJ2YWwoKCkgPT4gewog"
    "ICAgY3VycmVudFRlc3QucmVtYWluaW5nU2VjLS07CiAgICBpZiAoY3VycmVudFRlc3QucmVtYWluaW5nU2VjIDw9IDApIHsKICAg"
    "ICAgY2xlYXJJbnRlcnZhbCh0aW1lckludGVydmFsKTsKICAgICAgZmluaXNoVGVzdCgpOwogICAgICByZXR1cm47CiAgICB9CiAg"
    "ICBkcmF3KCk7CiAgfSwgMTAwMCk7Cn0KCmZ1bmN0aW9uIHJlbmRlclF1ZXN0aW9uKCkgewogIGNvbnN0IHQgPSBjdXJyZW50VGVz"
    "dDsKICBjb25zdCBxID0gdC5xdWVzdGlvbnNbdC5pbmRleF07CiAgY29uc3QgcGN0ID0gKCh0LmluZGV4ICsgMSkgLyB0LnF1ZXN0"
    "aW9ucy5sZW5ndGgpICogMTAwOwogIGRvY3VtZW50LmdldEVsZW1lbnRCeUlkKCJxdWl6UHJvZ3Jlc3MiKS5zdHlsZS53aWR0aCA9"
    "IGAke3BjdH0lYDsKCiAgY29uc3QgbGV0dGVycyA9IFsiQSIsICJCIiwgIkMiLCAiRCJdOwogIGxldCBodG1sID0gYAogICAgPHNw"
    "YW4gY2xhc3M9InEtYmxvY2stdGFnIj4ke3EuYmxvY2t9IOKAoiBTYXZvbCAke3QuaW5kZXggKyAxfSAvICR7dC5xdWVzdGlvbnMu"
    "bGVuZ3RofSDigKIgJHtxLndlaWdodH0gYmFsbDwvc3Bhbj4KICAgIDxkaXYgY2xhc3M9InEtdGV4dCI+JHt0LmluZGV4ICsgMX0u"
    "ICR7cS50ZXh0fTwvZGl2PgogIGA7CiAgaWYgKHEucVR5cGUgPT09ICJvcGVuIikgewogICAgaHRtbCArPSBgCiAgICAgIDxsYWJl"
    "bCBmb3I9Im9wZW5BbnNCb3giPkphdm9iaW5naXpuaSB5b3ppbmcgKG9jaGlxIHRvcHNoaXJpcSk6PC9sYWJlbD4KICAgICAgPHRl"
    "eHRhcmVhIGlkPSJvcGVuQW5zQm94IiByb3dzPSI0IiBwbGFjZWhvbGRlcj0iWWVjaGltIHZhIHFpc3FhIGFzb3NsYXNobmkga2ly"
    "aXRpbmcuLi4iIG9uaW5wdXQ9InNhdmVPcGVuQW5zd2VyKHRoaXMudmFsdWUpIj4ke3Eub3BlbkFuc3dlciB8fCAiIn08L3RleHRh"
    "cmVhPgogICAgICA8cCBzdHlsZT0iZm9udC1zaXplOjEycHg7Y29sb3I6dmFyKC0tbXV0ZWQpO21hcmdpbi10b3A6NnB4OyI+SXpv"
    "aDogT2NoaXEgdG9wc2hpcmlxbGFyIGthbWlkYSAxMiB0YSBiZWxnaWRhbiBpYm9yYXQgYXNvc2xhbmdhbiBqYXZvYiBiaWxhbiB0"
    "ZWtzaGlyaWxhZGkuPC9wPgogICAgYDsKICB9IGVsc2UgewogICAgaHRtbCArPSBgPGRpdiBjbGFzcz0ib3B0aW9ucyI+YCArIHEu"
    "b3B0aW9ucy5tYXAoKG9wdCwgaSkgPT4gYAogICAgICA8YnV0dG9uIHR5cGU9ImJ1dHRvbiIgY2xhc3M9Im9wdC1idG4gJHtxLnVz"
    "ZXJJZHggPT09IGkgPyAnc2VsZWN0ZWQnIDogJyd9IiBvbmNsaWNrPSJzZWxlY3RPcHQoJHtpfSkiPgogICAgICAgIDxzdHJvbmc+"
    "JHtsZXR0ZXJzW2ldfSk8L3N0cm9uZz4gJHtvcHR9CiAgICAgIDwvYnV0dG9uPgogICAgYCkuam9pbigiIikgKyBgPC9kaXY+YDsK"
    "ICB9CiAgZG9jdW1lbnQuZ2V0RWxlbWVudEJ5SWQoInF1ZXN0aW9uQXJlYSIpLmlubmVySFRNTCA9IGh0bWw7CiAgZG9jdW1lbnQu"
    "Z2V0RWxlbWVudEJ5SWQoInByZXZCdG4iKS5kaXNhYmxlZCA9IHQuaW5kZXggPT09IDA7CiAgZG9jdW1lbnQuZ2V0RWxlbWVudEJ5"
    "SWQoIm5leHRCdG4iKS5kaXNhYmxlZCA9IHQuaW5kZXggPT09IHQucXVlc3Rpb25zLmxlbmd0aCAtIDE7CiAgcmVuZGVyUGFsZXR0"
    "ZSgpOwp9CgpmdW5jdGlvbiBzZWxlY3RPcHQoaWR4KSB7CiAgY3VycmVudFRlc3QucXVlc3Rpb25zW2N1cnJlbnRUZXN0LmluZGV4"
    "XS51c2VySWR4ID0gaWR4OwogIHJlbmRlclF1ZXN0aW9uKCk7Cn0KCmZ1bmN0aW9uIHNhdmVPcGVuQW5zd2VyKHZhbCkgewogIGN1"
    "cnJlbnRUZXN0LnF1ZXN0aW9uc1tjdXJyZW50VGVzdC5pbmRleF0ub3BlbkFuc3dlciA9IHZhbDsKICByZW5kZXJQYWxldHRlKCk7"
    "Cn0KCmZ1bmN0aW9uIG5hdlF1ZXN0aW9uKGRlbHRhKSB7CiAgY29uc3QgbiA9IGN1cnJlbnRUZXN0LmluZGV4ICsgZGVsdGE7CiAg"
    "aWYgKG4gPj0gMCAmJiBuIDwgY3VycmVudFRlc3QucXVlc3Rpb25zLmxlbmd0aCkgewogICAgY3VycmVudFRlc3QuaW5kZXggPSBu"
    "OwogICAgcmVuZGVyUXVlc3Rpb24oKTsKICB9Cn0KCmZ1bmN0aW9uIGp1bXBRdWVzdGlvbihpKSB7CiAgY3VycmVudFRlc3QuaW5k"
    "ZXggPSBpOwogIHJlbmRlclF1ZXN0aW9uKCk7Cn0KCmZ1bmN0aW9uIHJlbmRlclBhbGV0dGUoKSB7CiAgY29uc3QgcGFsID0gZG9j"
    "dW1lbnQuZ2V0RWxlbWVudEJ5SWQoInF1ZXN0aW9uUGFsZXR0ZSIpOwogIHBhbC5pbm5lckhUTUwgPSBjdXJyZW50VGVzdC5xdWVz"
    "dGlvbnMubWFwKChxLCBpKSA9PiB7CiAgICBjb25zdCBkb25lID0gcS5xVHlwZSA9PT0gIm9wZW4iID8gKHEub3BlbkFuc3dlci50"
    "cmltKCkubGVuZ3RoID4gMCkgOiAocS51c2VySWR4ICE9PSBudWxsKTsKICAgIGNvbnN0IGNscyA9IGkgPT09IGN1cnJlbnRUZXN0"
    "LmluZGV4ID8gInAtZG90IGN1cnJlbnQiIDogKGRvbmUgPyAicC1kb3QgYW5zd2VyZWQiIDogInAtZG90Iik7CiAgICByZXR1cm4g"
    "YDxidXR0b24gY2xhc3M9IiR7Y2xzfSIgb25jbGljaz0ianVtcFF1ZXN0aW9uKCR7aX0pIj4ke2kgKyAxfTwvYnV0dG9uPmA7CiAg"
    "fSkuam9pbigiIik7Cn0KCmZ1bmN0aW9uIGNvbmZpcm1GaW5pc2goKSB7CiAgaWYgKGNvbmZpcm0oIlRlc3RuaSB5YWt1bmxhYiwg"
    "bmF0aWphbmkga28ncmlzaG5pIHhvaGxheXNpem1pPyIpKSBmaW5pc2hUZXN0KCk7Cn0KCmZ1bmN0aW9uIGZpbmlzaFRlc3QoKSB7"
    "CiAgY2xlYXJJbnRlcnZhbCh0aW1lckludGVydmFsKTsKICBjb25zdCB0ID0gY3VycmVudFRlc3Q7CiAgbGV0IGNvcnJlY3RDb3Vu"
    "dCA9IDA7CiAgbGV0IHNjb3JlID0gMDsKICBsZXQgbWF4U2NvcmUgPSAwOwoKICB0LnF1ZXN0aW9ucy5mb3JFYWNoKHEgPT4gewog"
    "ICAgbWF4U2NvcmUgKz0gcS53ZWlnaHQ7CiAgICBpZiAocS5xVHlwZSA9PT0gIm9wZW4iKSB7CiAgICAgIGlmIChxLm9wZW5BbnN3"
    "ZXIudHJpbSgpLmxlbmd0aCA+PSAxMikgewogICAgICAgIGNvcnJlY3RDb3VudCsrOwogICAgICAgIHNjb3JlICs9IHEud2VpZ2h0"
    "OwogICAgICB9CiAgICB9IGVsc2UgaWYgKHEudXNlcklkeCA9PT0gcS5jb3JyZWN0SWR4KSB7CiAgICAgIGNvcnJlY3RDb3VudCsr"
    "OwogICAgICBzY29yZSArPSBxLndlaWdodDsKICAgIH0KICB9KTsKICBzY29yZSA9IE1hdGgucm91bmQoc2NvcmUgKiAxMDApIC8g"
    "MTAwOwogIG1heFNjb3JlID0gTWF0aC5yb3VuZChtYXhTY29yZSAqIDEwMCkgLyAxMDA7CiAgY29uc3QgcGVyY2VudCA9IG1heFNj"
    "b3JlID4gMCA/IE1hdGgucm91bmQoKHNjb3JlIC8gbWF4U2NvcmUpICogMTAwMCkgLyAxMCA6IDA7CiAgY29uc3QgZHVyYXRpb25T"
    "ZWMgPSBNYXRoLm1heCgxLCBNYXRoLnJvdW5kKChEYXRlLm5vdygpIC0gdC5zdGFydGVkQXQpIC8gMTAwMCkpOwoKICBsZXQgdGll"
    "ciA9ICJOYXRpamEgcWF5ZCBldGlsZGkiOwogIGxldCB0aWVyQ2xhc3MgPSAiYi1yZWQiOwogIGlmICh0Lm1vZGUgPT09ICJhdHRl"
    "c3RhdGlvbiIpIHsKICAgIGlmIChzY29yZSA+PSA4MCkgeyB0aWVyID0gIvCfj4YgT2xpeSB0b2lmYSAoODArIGJhbGwpIjsgdGll"
    "ckNsYXNzID0gImItZ3JlZW4iOyB9CiAgICBlbHNlIGlmIChzY29yZSA+PSA3MCkgeyB0aWVyID0gIvCfpYcgQmlyaW5jaGkgdG9p"
    "ZmEgKDcwKyBiYWxsKSI7IHRpZXJDbGFzcyA9ICJiLWJsdWUiOyB9CiAgICBlbHNlIGlmIChzY29yZSA+PSA2MCkgeyB0aWVyID0g"
    "IvCfpYggSWtraW5jaGkgdG9pZmEgKDYwKyBiYWxsKSI7IHRpZXJDbGFzcyA9ICJiLWFtYmVyIjsgfQogICAgZWxzZSB7IHRpZXIg"
    "PSAiVG9pZmEgdWNodW4geWV0YXJsaSBlbWFzICg8NjAgYmFsbCkiOyB0aWVyQ2xhc3MgPSAiYi1yZWQiOyB9CiAgfSBlbHNlIHsK"
    "ICAgIGlmIChwZXJjZW50ID49IDg2KSB7IHRpZXIgPSAi8J+MnyBBJ2xvICg4NiUrIHVzdGFtYSBkYXJhamFzaSkiOyB0aWVyQ2xh"
    "c3MgPSAiYi1ncmVlbiI7IH0KICAgIGVsc2UgaWYgKHBlcmNlbnQgPj0gNzApIHsgdGllciA9ICLinIUgWWF4c2hpIGRhcmFqYSAo"
    "NzAlKykiOyB0aWVyQ2xhc3MgPSAiYi1ibHVlIjsgfQogICAgZWxzZSBpZiAocGVyY2VudCA+PSA2MCkgeyB0aWVyID0gIuKaoO+4"
    "jyBPJ3J0YSBkYXJhamEgKDYwJSspIjsgdGllckNsYXNzID0gImItYW1iZXIiOyB9CiAgICBlbHNlIHsgdGllciA9ICJUYXl5b3Jn"
    "YXJsaWtuaSBrdWNoYXl0aXJpc2ggemFydXIiOyB0aWVyQ2xhc3MgPSAiYi1yZWQiOyB9CiAgfQoKICBjb25zdCByZWNvcmQgPSB7"
    "CiAgICB1c2VyX2lkOiBjdXJyZW50VXNlci51c2VyX2lkLAogICAgZnVsbF9uYW1lOiBjdXJyZW50VXNlci5mdWxsX25hbWUsCiAg"
    "ICByb2xlOiAib3FpdHV2Y2hpIiwKICAgIHNjaG9vbDogY3VycmVudFVzZXIuc2Nob29sLAogICAgY2F0ZWdvcnk6IHQubW9kZSwK"
    "ICAgIHN1YmplY3Q6IHQuc3ViamVjdCwKICAgIHRpdGxlOiB0LnRpdGxlLAogICAgY29ycmVjdF9jb3VudDogY29ycmVjdENvdW50"
    "LAogICAgdG90YWxfcXVlc3Rpb25zOiB0LnF1ZXN0aW9ucy5sZW5ndGgsCiAgICBzY29yZSwKICAgIG1heF9zY29yZTogbWF4U2Nv"
    "cmUsCiAgICBwZXJjZW50LAogICAgZHVyYXRpb25fc2VjOiBkdXJhdGlvblNlYywKICAgIHRpZXIsCiAgICBjcmVhdGVkX2F0OiBu"
    "ZXcgRGF0ZSgpLnRvSVNPU3RyaW5nKCkuc2xpY2UoMCwgMTYpLnJlcGxhY2UoIlQiLCAiICIpCiAgfTsKCiAgLy8gU2F2ZSBsb2Nh"
    "bGx5ICYgdG8gYm90IEFQSQogIGNvbnN0IGhpc3QgPSBKU09OLnBhcnNlKGxvY2FsU3RvcmFnZS5nZXRJdGVtKCJrYXJtYW5hX3Rl"
    "YWNoZXJfaGlzdG9yeSIpIHx8ICJbXSIpOwogIGhpc3QudW5zaGlmdChyZWNvcmQpOwogIGxvY2FsU3RvcmFnZS5zZXRJdGVtKCJr"
    "YXJtYW5hX3RlYWNoZXJfaGlzdG9yeSIsIEpTT04uc3RyaW5naWZ5KGhpc3Quc2xpY2UoMCwgNTApKSk7CgogIGZldGNoKCIvYXBp"
    "L3NhdmUtcmVzdWx0IiwgewogICAgbWV0aG9kOiAiUE9TVCIsCiAgICBoZWFkZXJzOiB7ICJDb250ZW50LVR5cGUiOiAiYXBwbGlj"
    "YXRpb24vanNvbiIgfSwKICAgIGJvZHk6IEpTT04uc3RyaW5naWZ5KHJlY29yZCkKICB9KS5jYXRjaCgoKSA9PiB7fSk7CgogIGNv"
    "bnN0IG1pbnMgPSBNYXRoLmZsb29yKGR1cmF0aW9uU2VjIC8gNjApOwogIGNvbnN0IHNlY3MgPSBkdXJhdGlvblNlYyAlIDYwOwog"
    "IGRvY3VtZW50LmdldEVsZW1lbnRCeUlkKCJxdWl6VmlldyIpLmNsYXNzTGlzdC5hZGQoImhpZGRlbiIpOwogIGNvbnN0IHN1bSA9"
    "IGRvY3VtZW50LmdldEVsZW1lbnRCeUlkKCJzdW1tYXJ5VmlldyIpOwogIHN1bS5jbGFzc0xpc3QucmVtb3ZlKCJoaWRkZW4iKTsK"
    "ICBzdW0uaW5uZXJIVE1MID0gYAogICAgPGgyIHN0eWxlPSJjb2xvcjp2YXIoLS1uYXZ5KTttYXJnaW4tYm90dG9tOjhweDsiPvCf"
    "j4EgJHt0LnRpdGxlfSDigJQgWWFrdW5peSBuYXRpamE8L2gyPgogICAgPHNwYW4gY2xhc3M9ImJhZGdlICR7dGllckNsYXNzfSIg"
    "c3R5bGU9ImZvbnQtc2l6ZToxM3B4O3BhZGRpbmc6NXB4IDEycHg7bWFyZ2luLWJvdHRvbToxNHB4OyI+JHt0aWVyfTwvc3Bhbj4K"
    "ICAgIDxkaXYgY2xhc3M9ImtwaS1yb3ciPgogICAgICA8ZGl2IGNsYXNzPSJrcGkiPjxkaXYgY2xhc3M9ImstbGFiZWwiPlRvJ2cn"
    "cmkgamF2b2JsYXI8L2Rpdj48ZGl2IGNsYXNzPSJrLXZhbCI+JHtjb3JyZWN0Q291bnR9IC8gJHt0LnF1ZXN0aW9ucy5sZW5ndGh9"
    "PC9kaXY+PC9kaXY+CiAgICAgIDxkaXYgY2xhc3M9ImtwaSBncmVlbiI+PGRpdiBjbGFzcz0iay1sYWJlbCI+VG8ncGxhbmdhbiBi"
    "YWxsPC9kaXY+PGRpdiBjbGFzcz0iay12YWwiPiR7c2NvcmV9IC8gJHttYXhTY29yZX08L2Rpdj48L2Rpdj4KICAgICAgPGRpdiBj"
    "bGFzcz0ia3BpIGFtYmVyIj48ZGl2IGNsYXNzPSJrLWxhYmVsIj5PJ3psYXNodGlyaXNoPC9kaXY+PGRpdiBjbGFzcz0iay12YWwi"
    "PiR7cGVyY2VudH0lPC9kaXY+PC9kaXY+CiAgICAgIDxkaXYgY2xhc3M9ImtwaSI+PGRpdiBjbGFzcz0iay1sYWJlbCI+U2FyZmxh"
    "bmdhbiB2YXF0PC9kaXY+PGRpdiBjbGFzcz0iay12YWwiPiR7bWluc31kICR7c2Vjc31zPC9kaXY+PC9kaXY+CiAgICA8L2Rpdj4K"
    "ICAgIDxwIHN0eWxlPSJmb250LXNpemU6MTNweDtjb2xvcjp2YXIoLS1tdXRlZCk7bWFyZ2luLWJvdHRvbToxNnB4OyI+CiAgICAg"
    "IFBlZGFnb2c6IDxzdHJvbmc+JHtjdXJyZW50VXNlci5mdWxsX25hbWV9PC9zdHJvbmc+ICgke2N1cnJlbnRVc2VyLnNjaG9vbH0p"
    "LiBOYXRpamEgbWFrdGFiIHJhaGJhcmkgcGFuZWxpIHZhIHVtdW1peSBiYXphZ2EgeXVib3JpbGRpLgogICAgPC9wPgogICAgPGRp"
    "diBzdHlsZT0iZGlzcGxheTpmbGV4O2dhcDoxMHB4O2ZsZXgtd3JhcDp3cmFwOyI+CiAgICAgIDxidXR0b24gY2xhc3M9ImJ0biBi"
    "dG4tcHJpbWFyeSIgb25jbGljaz0ic2hvd0hvbWUoKSI+8J+PoCBCb3NoIG1lbnl1PC9idXR0b24+CiAgICAgIDxidXR0b24gY2xh"
    "c3M9ImJ0biBidG4tc2Vjb25kYXJ5IiBvbmNsaWNrPSJvcGVuUmVzdWx0c1NlY3Rpb24oKSI+8J+TiiAyMDI2LXlpbCBhdHRlc3Rh"
    "dHNpeWEgbmF0aWphbGFyaTwvYnV0dG9uPgogICAgPC9kaXY+CiAgYDsKfQoKZnVuY3Rpb24gcmVuZGVySGlzdG9yeSgpIHsKICBj"
    "b25zdCBoaXN0ID0gSlNPTi5wYXJzZShsb2NhbFN0b3JhZ2UuZ2V0SXRlbSgia2FybWFuYV90ZWFjaGVyX2hpc3RvcnkiKSB8fCAi"
    "W10iKTsKICBjb25zdCBjYXJkID0gZG9jdW1lbnQuZ2V0RWxlbWVudEJ5SWQoIm15SGlzdG9yeUNhcmQiKTsKICBpZiAoIWhpc3Qu"
    "bGVuZ3RoKSB7IGNhcmQuY2xhc3NMaXN0LmFkZCgiaGlkZGVuIik7IHJldHVybjsgfQogIGNhcmQuY2xhc3NMaXN0LnJlbW92ZSgi"
    "aGlkZGVuIik7CiAgY29uc3QgdGJvZHkgPSBkb2N1bWVudC5xdWVyeVNlbGVjdG9yKCIjbXlIaXN0b3J5VGFibGUgdGJvZHkiKTsK"
    "ICB0Ym9keS5pbm5lckhUTUwgPSBoaXN0LnNsaWNlKDAsIDEyKS5tYXAociA9PiBgCiAgICA8dHI+CiAgICAgIDx0ZD4ke3IudGl0"
    "bGV9PC90ZD4KICAgICAgPHRkPiR7ci5zdWJqZWN0fTwvdGQ+CiAgICAgIDx0ZD4ke3IuY29ycmVjdF9jb3VudH0vJHtyLnRvdGFs"
    "X3F1ZXN0aW9uc308L3RkPgogICAgICA8dGQ+PHN0cm9uZz4ke3Iuc2NvcmV9PC9zdHJvbmc+IC8gJHtyLm1heF9zY29yZX08L3Rk"
    "PgogICAgICA8dGQ+JHtyLnBlcmNlbnR9JTwvdGQ+CiAgICAgIDx0ZD4ke3IudGllcn08L3RkPgogICAgICA8dGQ+JHtyLmNyZWF0"
    "ZWRfYXR9PC90ZD4KICAgIDwvdHI+CiAgYCkuam9pbigiIik7Cn0KCi8qID09PT09PT09PT09PT09PT09PSAyMDI2IEFUVEVTVEFU"
    "SU9OIFJFU1VMVFMgJiBDSEFSVFMgPT09PT09PT09PT09PT09PT09ICovCmZ1bmN0aW9uIG9wZW5SZXN1bHRzU2VjdGlvbigpIHsK"
    "ICBkb2N1bWVudC5nZXRFbGVtZW50QnlJZCgiaG9tZVZpZXciKS5jbGFzc0xpc3QuYWRkKCJoaWRkZW4iKTsKICBkb2N1bWVudC5n"
    "ZXRFbGVtZW50QnlJZCgicXVpelZpZXciKS5jbGFzc0xpc3QuYWRkKCJoaWRkZW4iKTsKICBkb2N1bWVudC5nZXRFbGVtZW50QnlJ"
    "ZCgic3VtbWFyeVZpZXciKS5jbGFzc0xpc3QuYWRkKCJoaWRkZW4iKTsKICBkb2N1bWVudC5nZXRFbGVtZW50QnlJZCgicmVzdWx0"
    "czIwMjZWaWV3IikuY2xhc3NMaXN0LnJlbW92ZSgiaGlkZGVuIik7CiAgZG9jdW1lbnQuZ2V0RWxlbWVudEJ5SWQoIm9yZGVyUmVm"
    "VGV4dCIpLnRleHRDb250ZW50ID0gQVRUX0RBVEEub3JkZXJfcmVmOwoKICAvLyBQb3B1bGF0ZSBzdWJqZWN0IGZpbHRlciBmb3Ig"
    "ODYrCiAgY29uc3Qgc2YgPSBkb2N1bWVudC5nZXRFbGVtZW50QnlJZCgiaGlnaFN1YmpGaWx0ZXIiKTsKICBpZiAoc2Yub3B0aW9u"
    "cy5sZW5ndGggPD0gMSkgewogICAgY29uc3Qgc3VicyA9IFsuLi5uZXcgU2V0KEFUVF9EQVRBLmhpZ2hfc2NvcmVycy5tYXAoeCA9"
    "PiB4LnN1YmplY3QpKV0uc29ydCgpOwogICAgc3Vicy5mb3JFYWNoKHMgPT4gc2YuaW5uZXJIVE1MICs9IGA8b3B0aW9uIHZhbHVl"
    "PSIke3N9Ij4ke3N9PC9vcHRpb24+YCk7CiAgfQogIHJlbmRlclNwcmluZ0twaXNBbmRDaGFydHMoKTsKICByZW5kZXJTcHJpbmdU"
    "YWJsZSgpOwogIHJlbmRlckhpZ2hDaGFydHMoKTsKICByZW5kZXJIaWdoVGFibGUoKTsKfQoKZnVuY3Rpb24gc3dpdGNoUmVzVGFi"
    "KHRhYikgewogIGRvY3VtZW50LmdldEVsZW1lbnRCeUlkKCJ0YWJTcHJpbmciKS5jbGFzc0xpc3QudG9nZ2xlKCJhY3RpdmUiLCB0"
    "YWIgPT09ICJzcHJpbmciKTsKICBkb2N1bWVudC5nZXRFbGVtZW50QnlJZCgidGFiSGlnaCIpLmNsYXNzTGlzdC50b2dnbGUoImFj"
    "dGl2ZSIsIHRhYiA9PT0gImhpZ2giKTsKICBkb2N1bWVudC5nZXRFbGVtZW50QnlJZCgic3ByaW5nUGFuZWwiKS5jbGFzc0xpc3Qu"
    "dG9nZ2xlKCJoaWRkZW4iLCB0YWIgIT09ICJzcHJpbmciKTsKICBkb2N1bWVudC5nZXRFbGVtZW50QnlJZCgiaGlnaFBhbmVsIiku"
    "Y2xhc3NMaXN0LnRvZ2dsZSgiaGlkZGVuIiwgdGFiICE9PSAiaGlnaCIpOwogIGlmICh0YWIgPT09ICJzcHJpbmciKSByZW5kZXJT"
    "cHJpbmdLcGlzQW5kQ2hhcnRzKCk7CiAgZWxzZSByZW5kZXJIaWdoQ2hhcnRzKCk7Cn0KCmZ1bmN0aW9uIHJlbmRlclNwcmluZ0tw"
    "aXNBbmRDaGFydHMoKSB7CiAgY29uc3QgdCA9IEFUVF9EQVRBLnRvdGFsczsKICBkb2N1bWVudC5nZXRFbGVtZW50QnlJZCgic3By"
    "aW5nS3BpcyIpLmlubmVySFRNTCA9IGAKICAgIDxkaXYgY2xhc3M9ImtwaSI+PGRpdiBjbGFzcz0iay1sYWJlbCI+SmFtaSBpc2h0"
    "aXJva2NoaWxhcjwvZGl2PjxkaXYgY2xhc3M9ImstdmFsIj4ke3QucGFydGljaXBhbnRzfTwvZGl2PjwvZGl2PgogICAgPGRpdiBj"
    "bGFzcz0ia3BpIGdyZWVuIj48ZGl2IGNsYXNzPSJrLWxhYmVsIj5PbGl5IHRvaWZhIG9sZ2FubGFyPC9kaXY+PGRpdiBjbGFzcz0i"
    "ay12YWwiPiR7dC5vbGl5fTwvZGl2PjwvZGl2PgogICAgPGRpdiBjbGFzcz0ia3BpIj48ZGl2IGNsYXNzPSJrLWxhYmVsIj4xLXRv"
    "aWZhIG9sZ2FubGFyPC9kaXY+PGRpdiBjbGFzcz0iay12YWwiPiR7dC5iaXJpbmNoaX08L2Rpdj48L2Rpdj4KICAgIDxkaXYgY2xh"
    "c3M9ImtwaSBhbWJlciI+PGRpdiBjbGFzcz0iay1sYWJlbCI+Mi10b2lmYSBvbGdhbmxhcjwvZGl2PjxkaXYgY2xhc3M9ImstdmFs"
    "Ij4ke3QuaWtraW5jaGl9PC9kaXY+PC9kaXY+CiAgICA8ZGl2IGNsYXNzPSJrcGkgcmVkIj48ZGl2IGNsYXNzPSJrLWxhYmVsIj5P"
    "J3RhIG9sbWFnYW4gKG5hdmIuIHRhc2guKTwvZGl2PjxkaXYgY2xhc3M9ImstdmFsIj4ke3QuZXh0cmFfZmFpbGVkfTwvZGl2Pjwv"
    "ZGl2PgogICAgPGRpdiBjbGFzcz0ia3BpIGdyZWVuIj48ZGl2IGNsYXNzPSJrLWxhYmVsIj44NisgYmFsbCAoMTEtaWxvdmEpPC9k"
    "aXY+PGRpdiBjbGFzcz0iay12YWwiPiR7QVRUX0RBVEEuaGlnaF9zY29yZXJzLmxlbmd0aH08L2Rpdj48L2Rpdj4KICBgOwoKICBk"
    "cmF3RG9udXRDaGFydCgiZG9udXRDaGFydCIsIFsKICAgIHsgbGFiZWw6ICJPbGl5IHRvaWZhIiwgdmFsdWU6IHQub2xpeSwgY29s"
    "b3I6ICIjMTU4MDNkIiB9LAogICAgeyBsYWJlbDogIjEtdG9pZmEiLCB2YWx1ZTogdC5iaXJpbmNoaSwgY29sb3I6ICIjMWQ0ZWQ4"
    "IiB9LAogICAgeyBsYWJlbDogIjItdG9pZmEiLCB2YWx1ZTogdC5pa2tpbmNoaSwgY29sb3I6ICIjZDk3NzA2IiB9LAogICAgeyBs"
    "YWJlbDogIk8ndGEgb2xtYWdhbiIsIHZhbHVlOiB0LmV4dHJhX2ZhaWxlZCwgY29sb3I6ICIjZGMyNjI2IiB9LAogICAgeyBsYWJl"
    "bDogIk11dGF4YXNzaXMgc2FxbC4iLCB2YWx1ZTogdC5tdXRheGFzc2lzLCBjb2xvcjogIiM2NDc0OGIiIH0KICBdKTsKCiAgY29u"
    "c3QgdG9wMTAgPSBBVFRfREFUQS5zY2hvb2xzLnNsaWNlKCkuc29ydCgoYSwgYikgPT4gKGIub2xpeSArIGIuYmlyaW5jaGkpIC0g"
    "KGEub2xpeSArIGEuYmlyaW5jaGkpKS5zbGljZSgwLCAxMCk7CiAgZHJhd0JhckNoYXJ0KCJ0b3BTY2hvb2xzQ2hhcnQiLCB0b3Ax"
    "MC5tYXAocyA9PiAoeyBsYWJlbDogcy5zY2hvb2wucmVwbGFjZSgiLW1ha3RhYiIsICIiKSwgdmFsdWU6IHMub2xpeSArIHMuYmly"
    "aW5jaGksIGNvbG9yOiAiIzBmMzQ2MCIgfSkpKTsKfQoKZnVuY3Rpb24gcmVuZGVyU3ByaW5nVGFibGUoKSB7CiAgY29uc3QgcSA9"
    "IChkb2N1bWVudC5nZXRFbGVtZW50QnlJZCgic3ByaW5nU2VhcmNoIikudmFsdWUgfHwgIiIpLnRvTG93ZXJDYXNlKCk7CiAgY29u"
    "c3QgdGJvZHkgPSBkb2N1bWVudC5xdWVyeVNlbGVjdG9yKCIjc3ByaW5nVGFibGUgdGJvZHkiKTsKICBjb25zdCBteVNjaG9vbE51"
    "bSA9IGN1cnJlbnRVc2VyID8gcGFyc2VJbnQoY3VycmVudFVzZXIuc2Nob29sLCAxMCkgOiAtMTsKICB0Ym9keS5pbm5lckhUTUwg"
    "PSBBVFRfREFUQS5zY2hvb2xzCiAgICAuZmlsdGVyKHMgPT4gIXEgfHwgcy5zY2hvb2wudG9Mb3dlckNhc2UoKS5pbmNsdWRlcyhx"
    "KSB8fCBTdHJpbmcocy5udW0pID09PSBxKQogICAgLm1hcChzID0+IGAKICAgICAgPHRyIGNsYXNzPSIke3MubnVtID09PSBteVNj"
    "aG9vbE51bSA/ICdoaWdobGlnaHQtc2Nob29sJyA6ICcnfSI+CiAgICAgICAgPHRkPiR7cy5udW19PC90ZD4KICAgICAgICA8dGQ+"
    "PHN0cm9uZz4ke3Muc2Nob29sfTwvc3Ryb25nPjwvdGQ+CiAgICAgICAgPHRkPiR7cy5wYXJ0aWNpcGFudHN9PC90ZD4KICAgICAg"
    "ICA8dGQ+JHtzLm1hbmRhdG9yeX08L3RkPgogICAgICAgIDx0ZD4ke3MuZXh0cmFvcmRpbmFyeX08L3RkPgogICAgICAgIDx0ZD48"
    "c3BhbiBjbGFzcz0iYmFkZ2UgYi1yZWQiPiR7cy5leHRyYV9mYWlsZWR9PC9zcGFuPjwvdGQ+CiAgICAgICAgPHRkPjxzcGFuIGNs"
    "YXNzPSJiYWRnZSBiLWdyZWVuIj4ke3Mub2xpeX08L3NwYW4+PC90ZD4KICAgICAgICA8dGQ+PHNwYW4gY2xhc3M9ImJhZGdlIGIt"
    "Ymx1ZSI+JHtzLmJpcmluY2hpfTwvc3Bhbj48L3RkPgogICAgICAgIDx0ZD48c3BhbiBjbGFzcz0iYmFkZ2UgYi1hbWJlciI+JHtz"
    "Lmlra2luY2hpfTwvc3Bhbj48L3RkPgogICAgICAgIDx0ZD4ke3MubXV0YXhhc3Npc308L3RkPgogICAgICAgIDx0ZD4ke3Mubm90"
    "X2ZpdH08L3RkPgogICAgICAgIDx0ZD4ke3Mubm9fZGVncmVlX25vdF9maXR9PC90ZD4KICAgICAgICA8dGQ+JHtzLmV4Y3VzZWRf"
    "YWJzZW50fTwvdGQ+CiAgICAgIDwvdHI+CiAgICBgKS5qb2luKCIiKTsKfQoKZnVuY3Rpb24gcmVuZGVySGlnaENoYXJ0cygpIHsK"
    "ICBjb25zdCBieVN1YmogPSB7fTsKICBjb25zdCBieVNjb3JlID0ge307CiAgQVRUX0RBVEEuaGlnaF9zY29yZXJzLmZvckVhY2go"
    "eCA9PiB7CiAgICBjb25zdCBzaG9ydFMgPSB4LnN1YmplY3Quc3BsaXQoIiAoIilbMF07CiAgICBieVN1Ympbc2hvcnRTXSA9IChi"
    "eVN1Ympbc2hvcnRTXSB8fCAwKSArIDE7CiAgICBjb25zdCBiID0gYCR7eC5zY29yZX1gOwogICAgYnlTY29yZVtiXSA9IChieVNj"
    "b3JlW2JdIHx8IDApICsgMTsKICB9KTsKICBjb25zdCBzdWJqQXJyID0gT2JqZWN0LmVudHJpZXMoYnlTdWJqKS5zb3J0KChhLCBi"
    "KSA9PiBiWzFdIC0gYVsxXSkuc2xpY2UoMCwgOCkubWFwKChbbGFiZWwsIHZhbHVlXSkgPT4gKHsKICAgIGxhYmVsOiBsYWJlbC5s"
    "ZW5ndGggPiAxMiA/IGxhYmVsLnNsaWNlKDAsIDEyKSArICLigKYiIDogbGFiZWwsCiAgICB2YWx1ZSwKICAgIGNvbG9yOiAiIzE2"
    "NGI4YSIKICB9KSk7CiAgY29uc3Qgc2NvcmVBcnIgPSBPYmplY3QuZW50cmllcyhieVNjb3JlKS5zb3J0KChhLCBiKSA9PiBOdW1i"
    "ZXIoYVswXSkgLSBOdW1iZXIoYlswXSkpLm1hcCgoW2xhYmVsLCB2YWx1ZV0pID0+ICh7CiAgICBsYWJlbDogbGFiZWwgKyAiIGIi"
    "LAogICAgdmFsdWUsCiAgICBjb2xvcjogIiMxNTgwM2QiCiAgfSkpOwogIGRyYXdCYXJDaGFydCgiaGlnaFN1YmpDaGFydCIsIHN1"
    "YmpBcnIpOwogIGRyYXdCYXJDaGFydCgiaGlnaFNjb3JlQ2hhcnQiLCBzY29yZUFycik7Cn0KCmZ1bmN0aW9uIHJlbmRlckhpZ2hU"
    "YWJsZSgpIHsKICBjb25zdCBxID0gKGRvY3VtZW50LmdldEVsZW1lbnRCeUlkKCJoaWdoU2VhcmNoIikudmFsdWUgfHwgIiIpLnRv"
    "TG93ZXJDYXNlKCk7CiAgY29uc3Qgc2YgPSBkb2N1bWVudC5nZXRFbGVtZW50QnlJZCgiaGlnaFN1YmpGaWx0ZXIiKS52YWx1ZTsK"
    "ICBjb25zdCB0Ym9keSA9IGRvY3VtZW50LnF1ZXJ5U2VsZWN0b3IoIiNoaWdoVGFibGUgdGJvZHkiKTsKICB0Ym9keS5pbm5lckhU"
    "TUwgPSBBVFRfREFUQS5oaWdoX3Njb3JlcnMKICAgIC5maWx0ZXIoeCA9PiAoIXNmIHx8IHguc3ViamVjdCA9PT0gc2YpICYmICgh"
    "cSB8fCBgJHt4LmZ1bGxfbmFtZX0gJHt4LnNjaG9vbH0gJHt4LnN1YmplY3R9YC50b0xvd2VyQ2FzZSgpLmluY2x1ZGVzKHEpKSkK"
    "ICAgIC5tYXAoeCA9PiBgCiAgICAgIDx0cj4KICAgICAgICA8dGQ+JHt4Lm51bX08L3RkPgogICAgICAgIDx0ZD48c3Ryb25nPiR7"
    "eC5mdWxsX25hbWV9PC9zdHJvbmc+PC90ZD4KICAgICAgICA8dGQ+JHt4LnNjaG9vbH08L3RkPgogICAgICAgIDx0ZD4ke3guc3Vi"
    "amVjdH08L3RkPgogICAgICAgIDx0ZD48c3BhbiBjbGFzcz0iYmFkZ2UgYi1ncmVlbiI+JHt4LnNjb3JlfSBiYWxsPC9zcGFuPjwv"
    "dGQ+CiAgICAgICAgPHRkPiR7eC5jYXRlZ29yeX08L3RkPgogICAgICAgIDx0ZD4ke3guY2VydF9zZXJpZXN9ICR7eC5jZXJ0X251"
    "bWJlcn08L3RkPgogICAgICAgIDx0ZD4ke3gueWVhcn0gJHt4LnBlcmlvZH08L3RkPgogICAgICA8L3RyPgogICAgYCkuam9pbigi"
    "Iik7Cn0KCmZ1bmN0aW9uIGRyYXdEb251dENoYXJ0KGlkLCBpdGVtcykgewogIGNvbnN0IGMgPSBkb2N1bWVudC5nZXRFbGVtZW50"
    "QnlJZChpZCk7CiAgaWYgKCFjKSByZXR1cm47CiAgY29uc3QgY3R4ID0gYy5nZXRDb250ZXh0KCIyZCIpOwogIGN0eC5jbGVhclJl"
    "Y3QoMCwgMCwgYy53aWR0aCwgYy5oZWlnaHQpOwogIGNvbnN0IHRvdGFsID0gaXRlbXMucmVkdWNlKChzLCB4KSA9PiBzICsgeC52"
    "YWx1ZSwgMCkgfHwgMTsKICBjb25zdCBjeCA9IDEyMCwgY3kgPSAxMzAsIHIgPSA5MDsKICBsZXQgYW5nbGUgPSAtTWF0aC5QSSAv"
    "IDI7CiAgaXRlbXMuZm9yRWFjaChpdCA9PiB7CiAgICBjb25zdCBzbGljZSA9IChpdC52YWx1ZSAvIHRvdGFsKSAqIE1hdGguUEkg"
    "KiAyOwogICAgY3R4LmJlZ2luUGF0aCgpOwogICAgY3R4Lm1vdmVUbyhjeCwgY3kpOwogICAgY3R4LmFyYyhjeCwgY3ksIHIsIGFu"
    "Z2xlLCBhbmdsZSArIHNsaWNlKTsKICAgIGN0eC5jbG9zZVBhdGgoKTsKICAgIGN0eC5maWxsU3R5bGUgPSBpdC5jb2xvcjsKICAg"
    "IGN0eC5maWxsKCk7CiAgICBhbmdsZSArPSBzbGljZTsKICB9KTsKICBjdHguYmVnaW5QYXRoKCk7CiAgY3R4LmFyYyhjeCwgY3ks"
    "IDQ4LCAwLCBNYXRoLlBJICogMik7CiAgY3R4LmZpbGxTdHlsZSA9ICIjZmZmIjsKICBjdHguZmlsbCgpOwogIGN0eC5maWxsU3R5"
    "bGUgPSAiIzBmMzQ2MCI7CiAgY3R4LmZvbnQgPSAiYm9sZCAxOHB4IHNhbnMtc2VyaWYiOwogIGN0eC50ZXh0QWxpZ24gPSAiY2Vu"
    "dGVyIjsKICBjdHguZmlsbFRleHQoU3RyaW5nKHRvdGFsKSwgY3gsIGN5ICsgNCk7CiAgY3R4LmZvbnQgPSAiMTFweCBzYW5zLXNl"
    "cmlmIjsKICBjdHguZmlsbFN0eWxlID0gIiM0NzU1NjkiOwogIGN0eC5maWxsVGV4dCgiamFtaSIsIGN4LCBjeSArIDE5KTsKCiAg"
    "Ly8gTGVnZW5kCiAgY3R4LnRleHRBbGlnbiA9ICJsZWZ0IjsKICBpdGVtcy5mb3JFYWNoKChpdCwgaSkgPT4gewogICAgY29uc3Qg"
    "bHggPSAyNDAsIGx5ID0gNTAgKyBpICogMzY7CiAgICBjdHguZmlsbFN0eWxlID0gaXQuY29sb3I7CiAgICBjdHguZmlsbFJlY3Qo"
    "bHgsIGx5LCAxNCwgMTQpOwogICAgY3R4LmZpbGxTdHlsZSA9ICIjMGYxNzJhIjsKICAgIGN0eC5mb250ID0gImJvbGQgMTJweCBz"
    "YW5zLXNlcmlmIjsKICAgIGN0eC5maWxsVGV4dChgJHtpdC5sYWJlbH1gLCBseCArIDIyLCBseSArIDExKTsKICAgIGN0eC5maWxs"
    "U3R5bGUgPSAiIzQ3NTU2OSI7CiAgICBjdHguZm9udCA9ICIxMS41cHggc2Fucy1zZXJpZiI7CiAgICBjdHguZmlsbFRleHQoYCR7"
    "aXQudmFsdWV9ICgke01hdGgucm91bmQoaXQudmFsdWUgKiAxMDAgLyB0b3RhbCl9JSlgLCBseCArIDIyLCBseSArIDI1KTsKICB9"
    "KTsKfQoKZnVuY3Rpb24gZHJhd0JhckNoYXJ0KGlkLCBpdGVtcykgewogIGNvbnN0IGMgPSBkb2N1bWVudC5nZXRFbGVtZW50QnlJ"
    "ZChpZCk7CiAgaWYgKCFjKSByZXR1cm47CiAgY29uc3QgY3R4ID0gYy5nZXRDb250ZXh0KCIyZCIpOwogIGN0eC5jbGVhclJlY3Qo"
    "MCwgMCwgYy53aWR0aCwgYy5oZWlnaHQpOwogIGlmICghaXRlbXMubGVuZ3RoKSByZXR1cm47CiAgY29uc3QgbWF4ViA9IE1hdGgu"
    "bWF4KC4uLml0ZW1zLm1hcCh4ID0+IHgudmFsdWUpLCAxKTsKICBjb25zdCBwYWRMID0gMzQsIHBhZEIgPSA0NiwgcGFkVCA9IDI0"
    "LCBwYWRSID0gMTQ7CiAgY29uc3QgdyA9IGMud2lkdGggLSBwYWRMIC0gcGFkUjsKICBjb25zdCBoID0gYy5oZWlnaHQgLSBwYWRU"
    "IC0gcGFkQjsKICBjb25zdCBidyA9IE1hdGgubWluKDM2LCAodyAvIGl0ZW1zLmxlbmd0aCkgKiAwLjY4KTsKICBjb25zdCBnYXAg"
    "PSB3IC8gaXRlbXMubGVuZ3RoOwoKICBjdHguc3Ryb2tlU3R5bGUgPSAiI2UyZThmMCI7CiAgY3R4LmJlZ2luUGF0aCgpOwogIGN0"
    "eC5tb3ZlVG8ocGFkTCwgcGFkVCArIGgpOwogIGN0eC5saW5lVG8ocGFkTCArIHcsIHBhZFQgKyBoKTsKICBjdHguc3Ryb2tlKCk7"
    "CgogIGl0ZW1zLmZvckVhY2goKGl0LCBpKSA9PiB7CiAgICBjb25zdCBiaCA9IChpdC52YWx1ZSAvIG1heFYpICogaDsKICAgIGNv"
    "bnN0IHggPSBwYWRMICsgaSAqIGdhcCArIChnYXAgLSBidykgLyAyOwogICAgY29uc3QgeSA9IHBhZFQgKyBoIC0gYmg7CiAgICBj"
    "dHguZmlsbFN0eWxlID0gaXQuY29sb3I7CiAgICBjdHguZmlsbFJlY3QoeCwgeSwgYncsIGJoKTsKICAgIGN0eC5maWxsU3R5bGUg"
    "PSAiIzBmMTcyYSI7CiAgICBjdHguZm9udCA9ICJib2xkIDExcHggc2Fucy1zZXJpZiI7CiAgICBjdHgudGV4dEFsaWduID0gImNl"
    "bnRlciI7CiAgICBjdHguZmlsbFRleHQoU3RyaW5nKGl0LnZhbHVlKSwgeCArIGJ3IC8gMiwgeSAtIDUpOwogICAgY3R4LnNhdmUo"
    "KTsKICAgIGN0eC50cmFuc2xhdGUoeCArIGJ3IC8gMiwgcGFkVCArIGggKyAxNCk7CiAgICBjdHgucm90YXRlKGl0ZW1zLmxlbmd0"
    "aCA+IDYgPyAtMC4zNSA6IDApOwogICAgY3R4LmZpbGxTdHlsZSA9ICIjNDc1NTY5IjsKICAgIGN0eC5mb250ID0gIjEwLjVweCBz"
    "YW5zLXNlcmlmIjsKICAgIGN0eC5maWxsVGV4dChpdC5sYWJlbCwgMCwgMCk7CiAgICBjdHgucmVzdG9yZSgpOwogIH0pOwp9Cgpp"
    "bml0KCk7Cjwvc2NyaXB0Pgo8L2JvZHk+CjwvaHRtbD4K"
)

EMBEDDED_DIRECTOR_HTML_B64 = (
    "PCFET0NUWVBFIGh0bWw+CjxodG1sIGxhbmc9InV6Ij4KPGhlYWQ+CjxtZXRhIGNoYXJzZXQ9IlVURi04Ij4KPG1ldGEgbmFtZT0i"
    "dmlld3BvcnQiIGNvbnRlbnQ9IndpZHRoPWRldmljZS13aWR0aCwgaW5pdGlhbC1zY2FsZT0xLjAiPgo8dGl0bGU+S2FybWFuYSBU"
    "YSdsaW0g4oCUIE1ha3RhYiBSYWhiYXJsYXJpIFdlYiBQbGF0Zm9ybWFzaTwvdGl0bGU+CjxzdHlsZT4KICA6cm9vdCB7CiAgICAt"
    "LWJnOiAjZjNmNmZiOwogICAgLS1zdXJmYWNlOiAjZmZmZmZmOwogICAgLS1zdXJmYWNlLTI6ICNlY2YxZjg7CiAgICAtLW5hdnk6"
    "ICMwYzJkNTc7CiAgICAtLW5hdnktMjogIzFiNGY4YzsKICAgIC0tdGVhbDogIzBmNzY2ZTsKICAgIC0tdGVhbC1iZzogI2NjZmJm"
    "MTsKICAgIC0tZ3JlZW46ICMxNTgwM2Q7CiAgICAtLWdyZWVuLWJnOiAjZGNmY2U3OwogICAgLS1hbWJlcjogI2I0NTMwOTsKICAg"
    "IC0tYW1iZXItYmc6ICNmZWYzYzc7CiAgICAtLXJlZDogI2I5MWMxYzsKICAgIC0tcmVkLWJnOiAjZmVlMmUyOwogICAgLS10ZXh0"
    "OiAjMGYxNzJhOwogICAgLS1tdXRlZDogIzQ3NTU2OTsKICAgIC0tYm9yZGVyOiAjZDVkZmVjOwogICAgLS1yYWRpdXM6IDE0cHg7"
    "CiAgICAtLXNoYWRvdzogMCA4cHggMjRweCByZ2JhKDEyLCA0NSwgODcsIDAuMDgpOwogIH0KICAqIHsgYm94LXNpemluZzogYm9y"
    "ZGVyLWJveDsgbWFyZ2luOiAwOyBwYWRkaW5nOiAwOyB9CiAgYm9keSB7CiAgICBmb250LWZhbWlseTogLWFwcGxlLXN5c3RlbSwg"
    "QmxpbmtNYWNTeXN0ZW1Gb250LCAiU2Vnb2UgVUkiLCBSb2JvdG8sIEFyaWFsLCBzYW5zLXNlcmlmOwogICAgYmFja2dyb3VuZDog"
    "dmFyKC0tYmcpOwogICAgY29sb3I6IHZhcigtLXRleHQpOwogICAgbGluZS1oZWlnaHQ6IDEuNTsKICAgIHBhZGRpbmctYm90dG9t"
    "OiA0MHB4OwogIH0KICAudG9wYmFyIHsKICAgIGJhY2tncm91bmQ6IGxpbmVhci1ncmFkaWVudCgxMzVkZWcsIHZhcigtLW5hdnkp"
    "LCB2YXIoLS10ZWFsKSk7CiAgICBjb2xvcjogI2ZmZjsKICAgIHBhZGRpbmc6IDE2cHggMjBweDsKICAgIGJveC1zaGFkb3c6IHZh"
    "cigtLXNoYWRvdyk7CiAgICBwb3NpdGlvbjogc3RpY2t5OwogICAgdG9wOiAwOwogICAgei1pbmRleDogNTA7CiAgfQogIC50b3Bi"
    "YXItaW5uZXIgewogICAgbWF4LXdpZHRoOiAxMTIwcHg7CiAgICBtYXJnaW46IDAgYXV0bzsKICAgIGRpc3BsYXk6IGZsZXg7CiAg"
    "ICBmbGV4LXdyYXA6IHdyYXA7CiAgICBqdXN0aWZ5LWNvbnRlbnQ6IHNwYWNlLWJldHdlZW47CiAgICBhbGlnbi1pdGVtczogY2Vu"
    "dGVyOwogICAgZ2FwOiAxMnB4OwogIH0KICAuYnJhbmQgaDEgeyBmb250LXNpemU6IDE4cHg7IGZvbnQtd2VpZ2h0OiA3MDA7IH0K"
    "ICAuYnJhbmQgcCB7IGZvbnQtc2l6ZTogMTJweDsgY29sb3I6ICNjY2ZiZjE7IG1hcmdpbi10b3A6IDJweDsgfQogIC51c2VyLXBp"
    "bGwgewogICAgZGlzcGxheTogZmxleDsgYWxpZ24taXRlbXM6IGNlbnRlcjsgZ2FwOiAxMHB4OwogICAgYmFja2dyb3VuZDogcmdi"
    "YSgyNTUsMjU1LDI1NSwwLjE2KTsKICAgIGJvcmRlcjogMXB4IHNvbGlkIHJnYmEoMjU1LDI1NSwyNTUsMC4yNCk7CiAgICBwYWRk"
    "aW5nOiA2cHggMTJweDsgYm9yZGVyLXJhZGl1czogOTk5cHg7IGZvbnQtc2l6ZTogMTIuNXB4OwogIH0KICAudXNlci1waWxsIGJ1"
    "dHRvbiB7CiAgICBiYWNrZ3JvdW5kOiByZ2JhKDI1NSwyNTUsMjU1LDAuMjQpOyBib3JkZXI6IG5vbmU7IGNvbG9yOiAjZmZmOwog"
    "ICAgcGFkZGluZzogNHB4IDEwcHg7IGJvcmRlci1yYWRpdXM6IDk5OXB4OyBmb250LXNpemU6IDExLjVweDsgY3Vyc29yOiBwb2lu"
    "dGVyOyBmb250LXdlaWdodDogNjAwOwogIH0KICAuY29udGFpbmVyIHsgbWF4LXdpZHRoOiAxMTIwcHg7IG1hcmdpbjogMjBweCBh"
    "dXRvOyBwYWRkaW5nOiAwIDE2cHg7IH0KICAuY2FyZCB7CiAgICBiYWNrZ3JvdW5kOiB2YXIoLS1zdXJmYWNlKTsgYm9yZGVyOiAx"
    "cHggc29saWQgdmFyKC0tYm9yZGVyKTsKICAgIGJvcmRlci1yYWRpdXM6IHZhcigtLXJhZGl1cyk7IHBhZGRpbmc6IDIwcHg7IGJv"
    "eC1zaGFkb3c6IHZhcigtLXNoYWRvdyk7IG1hcmdpbi1ib3R0b206IDE4cHg7CiAgfQogIC5oZXJvLWdyaWQgeyBkaXNwbGF5OiBn"
    "cmlkOyBncmlkLXRlbXBsYXRlLWNvbHVtbnM6IHJlcGVhdChhdXRvLWZpdCwgbWlubWF4KDI0MHB4LCAxZnIpKTsgZ2FwOiAxNHB4"
    "OyBtYXJnaW4tdG9wOiAxNHB4OyB9CiAgLm1vZGUtYnRuIHsKICAgIHRleHQtYWxpZ246IGxlZnQ7IGJhY2tncm91bmQ6IHZhcigt"
    "LXN1cmZhY2UpOyBib3JkZXI6IDEuNXB4IHNvbGlkIHZhcigtLWJvcmRlcik7CiAgICBib3JkZXItcmFkaXVzOiB2YXIoLS1yYWRp"
    "dXMpOyBwYWRkaW5nOiAxOHB4OyBjdXJzb3I6IHBvaW50ZXI7CiAgICB0cmFuc2l0aW9uOiBhbGwgMC4xOHMgZWFzZTsgZGlzcGxh"
    "eTogZmxleDsgZmxleC1kaXJlY3Rpb246IGNvbHVtbjsgZ2FwOiA4cHg7CiAgICBib3gtc2hhZG93OiAwIDNweCAxMHB4IHJnYmEo"
    "MTIsIDQ1LCA4NywgMC4wNCk7CiAgfQogIC5tb2RlLWJ0bjpob3ZlciB7IGJvcmRlci1jb2xvcjogdmFyKC0tdGVhbCk7IHRyYW5z"
    "Zm9ybTogdHJhbnNsYXRlWSgtMnB4KTsgYm94LXNoYWRvdzogMCAxMHB4IDIycHggcmdiYSgxMiw0NSw4NywwLjEpOyB9CiAgLm1v"
    "ZGUtaWNvbiB7IGZvbnQtc2l6ZTogMjZweDsgfQogIC5tb2RlLXRpdGxlIHsgZm9udC1zaXplOiAxNS41cHg7IGZvbnQtd2VpZ2h0"
    "OiA3MDA7IGNvbG9yOiB2YXIoLS1uYXZ5KTsgfQogIC5tb2RlLW1ldGEgeyBmb250LXNpemU6IDEyLjVweDsgY29sb3I6IHZhcigt"
    "LW11dGVkKTsgfQogIC5tb2RlLXRhZyB7CiAgICBhbGlnbi1zZWxmOiBmbGV4LXN0YXJ0OyBmb250LXNpemU6IDExcHg7IGZvbnQt"
    "d2VpZ2h0OiA3MDA7CiAgICBwYWRkaW5nOiAzcHggOXB4OyBib3JkZXItcmFkaXVzOiA5OTlweDsgYmFja2dyb3VuZDogdmFyKC0t"
    "dGVhbC1iZyk7IGNvbG9yOiB2YXIoLS10ZWFsKTsgbWFyZ2luLXRvcDogYXV0bzsKICB9CiAgLm1vZGUtYnRuLmdvbGQtY2FyZCB7"
    "IGJvcmRlci1jb2xvcjogI2U2Y2Y3YTsgYmFja2dyb3VuZDogbGluZWFyLWdyYWRpZW50KDE4MGRlZywgI2ZmZmRmNSwgI2ZmZmZm"
    "Zik7IH0KICAubW9kZS1idG4uZ29sZC1jYXJkIC5tb2RlLXRhZyB7IGJhY2tncm91bmQ6IHZhcigtLWFtYmVyLWJnKTsgY29sb3I6"
    "IHZhcigtLWFtYmVyKTsgfQogIC5idG4gewogICAgZGlzcGxheTogaW5saW5lLWZsZXg7IGFsaWduLWl0ZW1zOiBjZW50ZXI7IGp1"
    "c3RpZnktY29udGVudDogY2VudGVyOyBnYXA6IDZweDsKICAgIHBhZGRpbmc6IDEwcHggMTZweDsgYm9yZGVyLXJhZGl1czogMTBw"
    "eDsgYm9yZGVyOiAxcHggc29saWQgdHJhbnNwYXJlbnQ7CiAgICBmb250LXNpemU6IDE0cHg7IGZvbnQtd2VpZ2h0OiA2MDA7IGN1"
    "cnNvcjogcG9pbnRlcjsKICB9CiAgLmJ0bi1wcmltYXJ5IHsgYmFja2dyb3VuZDogdmFyKC0tbmF2eSk7IGNvbG9yOiAjZmZmOyB9"
    "CiAgLmJ0bi1wcmltYXJ5OmhvdmVyIHsgYmFja2dyb3VuZDogdmFyKC0tbmF2eS0yKTsgfQogIC5idG4tc2Vjb25kYXJ5IHsgYmFj"
    "a2dyb3VuZDogdmFyKC0tc3VyZmFjZS0yKTsgY29sb3I6IHZhcigtLW5hdnkpOyBib3JkZXItY29sb3I6IHZhcigtLWJvcmRlcik7"
    "IH0KICAuYnRuLWRhbmdlciB7IGJhY2tncm91bmQ6IHZhcigtLXJlZC1iZyk7IGNvbG9yOiB2YXIoLS1yZWQpOyBib3JkZXItY29s"
    "b3I6ICNmZWNhY2E7IH0KICAuYnRuLXN1Y2Nlc3MgeyBiYWNrZ3JvdW5kOiB2YXIoLS1ncmVlbik7IGNvbG9yOiAjZmZmOyB9CiAg"
    "LmZvcm0tZ3JpZCB7IGRpc3BsYXk6IGdyaWQ7IGdyaWQtdGVtcGxhdGUtY29sdW1uczogcmVwZWF0KGF1dG8tZml0LCBtaW5tYXgo"
    "MjMwcHgsIDFmcikpOyBnYXA6IDE0cHg7IG1hcmdpbi10b3A6IDE0cHg7IH0KICBsYWJlbCB7IGRpc3BsYXk6IGJsb2NrOyBmb250"
    "LXNpemU6IDEyLjVweDsgZm9udC13ZWlnaHQ6IDYwMDsgY29sb3I6IHZhcigtLW11dGVkKTsgbWFyZ2luLWJvdHRvbTogNnB4OyB9"
    "CiAgaW5wdXQsIHNlbGVjdCB7CiAgICB3aWR0aDogMTAwJTsgcGFkZGluZzogMTBweCAxMnB4OyBib3JkZXI6IDFweCBzb2xpZCB2"
    "YXIoLS1ib3JkZXIpOyBib3JkZXItcmFkaXVzOiAxMHB4OwogICAgZm9udC1zaXplOiAxNHB4OyBiYWNrZ3JvdW5kOiAjZmZmOyBj"
    "b2xvcjogdmFyKC0tdGV4dCk7CiAgfQogIC5uYXYtdGFicyB7IGRpc3BsYXk6IGZsZXg7IGZsZXgtd3JhcDogd3JhcDsgZ2FwOiA4"
    "cHg7IG1hcmdpbi1ib3R0b206IDE2cHg7IH0KICAudGFiLWJ0biB7CiAgICBwYWRkaW5nOiA4cHggMTRweDsgYm9yZGVyLXJhZGl1"
    "czogOTk5cHg7IGJvcmRlcjogMXB4IHNvbGlkIHZhcigtLWJvcmRlcik7CiAgICBiYWNrZ3JvdW5kOiB2YXIoLS1zdXJmYWNlKTsg"
    "Y29sb3I6IHZhcigtLW11dGVkKTsgZm9udC13ZWlnaHQ6IDYwMDsgZm9udC1zaXplOiAxM3B4OyBjdXJzb3I6IHBvaW50ZXI7CiAg"
    "fQogIC50YWItYnRuLmFjdGl2ZSB7IGJhY2tncm91bmQ6IHZhcigtLW5hdnkpOyBjb2xvcjogI2ZmZjsgYm9yZGVyLWNvbG9yOiB2"
    "YXIoLS1uYXZ5KTsgfQogIC5rcGktcm93IHsgZGlzcGxheTogZ3JpZDsgZ3JpZC10ZW1wbGF0ZS1jb2x1bW5zOiByZXBlYXQoYXV0"
    "by1maXQsIG1pbm1heCgxNTBweCwgMWZyKSk7IGdhcDogMTJweDsgbWFyZ2luLWJvdHRvbTogMThweDsgfQogIC5rcGkgeyBiYWNr"
    "Z3JvdW5kOiB2YXIoLS1zdXJmYWNlKTsgYm9yZGVyOiAxcHggc29saWQgdmFyKC0tYm9yZGVyKTsgYm9yZGVyLXJhZGl1czogMTJw"
    "eDsgcGFkZGluZzogMTRweDsgfQogIC5rcGkgLmstbGFiZWwgeyBmb250LXNpemU6IDEycHg7IGNvbG9yOiB2YXIoLS1tdXRlZCk7"
    "IGZvbnQtd2VpZ2h0OiA2MDA7IH0KICAua3BpIC5rLXZhbCB7IGZvbnQtc2l6ZTogMjRweDsgZm9udC13ZWlnaHQ6IDgwMDsgY29s"
    "b3I6IHZhcigtLW5hdnkpOyBtYXJnaW4tdG9wOiA0cHg7IH0KICAua3BpLmdyZWVuIC5rLXZhbCB7IGNvbG9yOiB2YXIoLS1ncmVl"
    "bik7IH0KICAua3BpLmFtYmVyIC5rLXZhbCB7IGNvbG9yOiB2YXIoLS1hbWJlcik7IH0KICAua3BpLnJlZCAuay12YWwgeyBjb2xv"
    "cjogdmFyKC0tcmVkKTsgfQogIC5jaGFydC1ncmlkIHsgZGlzcGxheTogZ3JpZDsgZ3JpZC10ZW1wbGF0ZS1jb2x1bW5zOiByZXBl"
    "YXQoYXV0by1maXQsIG1pbm1heCgzMjBweCwgMWZyKSk7IGdhcDogMTZweDsgbWFyZ2luLWJvdHRvbTogMThweDsgfQogIC5jaGFy"
    "dC1ib3ggeyBiYWNrZ3JvdW5kOiB2YXIoLS1zdXJmYWNlKTsgYm9yZGVyOiAxcHggc29saWQgdmFyKC0tYm9yZGVyKTsgYm9yZGVy"
    "LXJhZGl1czogMTJweDsgcGFkZGluZzogMTZweDsgfQogIC5jaGFydC1ib3ggaDMgeyBmb250LXNpemU6IDE0LjVweDsgY29sb3I6"
    "IHZhcigtLW5hdnkpOyBtYXJnaW4tYm90dG9tOiAxMnB4OyB9CiAgLnRhYmxlLXdyYXAgeyBvdmVyZmxvdy14OiBhdXRvOyBib3Jk"
    "ZXI6IDFweCBzb2xpZCB2YXIoLS1ib3JkZXIpOyBib3JkZXItcmFkaXVzOiAxMnB4OyB9CiAgdGFibGUgeyB3aWR0aDogMTAwJTsg"
    "Ym9yZGVyLWNvbGxhcHNlOiBjb2xsYXBzZTsgZm9udC1zaXplOiAxMi44cHg7IGJhY2tncm91bmQ6ICNmZmY7IH0KICB0aCwgdGQg"
    "eyBwYWRkaW5nOiA5cHggMTBweDsgYm9yZGVyLWJvdHRvbTogMXB4IHNvbGlkICNlN2VkZjU7IHRleHQtYWxpZ246IGxlZnQ7IHdo"
    "aXRlLXNwYWNlOiBub3dyYXA7IH0KICB0aCB7IGJhY2tncm91bmQ6IHZhcigtLW5hdnkpOyBjb2xvcjogI2ZmZjsgZm9udC13ZWln"
    "aHQ6IDYwMDsgcG9zaXRpb246IHN0aWNreTsgdG9wOiAwOyB9CiAgdHIuaGlnaGxpZ2h0LXNjaG9vbCB0ZCB7IGJhY2tncm91bmQ6"
    "ICNmZWY5YzMgIWltcG9ydGFudDsgZm9udC13ZWlnaHQ6IDYwMDsgfQogIC5iYWRnZSB7IGRpc3BsYXk6IGlubGluZS1ibG9jazsg"
    "cGFkZGluZzogMnB4IDhweDsgYm9yZGVyLXJhZGl1czogOTk5cHg7IGZvbnQtc2l6ZTogMTFweDsgZm9udC13ZWlnaHQ6IDcwMDsg"
    "fQogIC5iLWdyZWVuIHsgYmFja2dyb3VuZDogdmFyKC0tZ3JlZW4tYmcpOyBjb2xvcjogdmFyKC0tZ3JlZW4pOyB9CiAgLmItYmx1"
    "ZSB7IGJhY2tncm91bmQ6ICNkYmVhZmU7IGNvbG9yOiAjMWQ0ZWQ4OyB9CiAgLmItYW1iZXIgeyBiYWNrZ3JvdW5kOiB2YXIoLS1h"
    "bWJlci1iZyk7IGNvbG9yOiB2YXIoLS1hbWJlcik7IH0KICAuYi1yZWQgeyBiYWNrZ3JvdW5kOiB2YXIoLS1yZWQtYmcpOyBjb2xv"
    "cjogdmFyKC0tcmVkKTsgfQogIC5xdWl6LWhlYWRlciB7CiAgICBkaXNwbGF5OiBmbGV4OyBmbGV4LXdyYXA6IHdyYXA7IGp1c3Rp"
    "ZnktY29udGVudDogc3BhY2UtYmV0d2VlbjsgYWxpZ24taXRlbXM6IGNlbnRlcjsKICAgIGdhcDogMTBweDsgcGFkZGluZy1ib3R0"
    "b206IDEycHg7IGJvcmRlci1ib3R0b206IDFweCBzb2xpZCB2YXIoLS1ib3JkZXIpOyBtYXJnaW4tYm90dG9tOiAxNHB4OwogIH0K"
    "ICAudGltZXItYm94IHsKICAgIGZvbnQtZmFtaWx5OiB1aS1tb25vc3BhY2UsIFNGTW9uby1SZWd1bGFyLCBNZW5sbywgbW9ub3Nw"
    "YWNlOwogICAgZm9udC1zaXplOiAxNnB4OyBmb250LXdlaWdodDogODAwOyBwYWRkaW5nOiA2cHggMTJweDsgYm9yZGVyLXJhZGl1"
    "czogMTBweDsgYmFja2dyb3VuZDogI2UwZWNmZjsgY29sb3I6IHZhcigtLW5hdnkpOwogIH0KICAucHJvZ3Jlc3MtYmFyIHsgaGVp"
    "Z2h0OiA4cHg7IGJhY2tncm91bmQ6IHZhcigtLXN1cmZhY2UtMik7IGJvcmRlci1yYWRpdXM6IDk5OXB4OyBvdmVyZmxvdzogaGlk"
    "ZGVuOyBtYXJnaW4tYm90dG9tOiAxNnB4OyB9CiAgLnByb2dyZXNzLWZpbGwgeyBoZWlnaHQ6IDEwMCU7IGJhY2tncm91bmQ6IGxp"
    "bmVhci1ncmFkaWVudCg5MGRlZywgdmFyKC0tbmF2eSksIHZhcigtLXRlYWwpKTsgdHJhbnNpdGlvbjogd2lkdGggMC4ycyBlYXNl"
    "OyB9CiAgLnEtYmxvY2stdGFnIHsgZm9udC1zaXplOiAxMS41cHg7IGZvbnQtd2VpZ2h0OiA3MDA7IGNvbG9yOiB2YXIoLS10ZWFs"
    "KTsgYmFja2dyb3VuZDogI2YwZmRmYTsgYm9yZGVyOiAxcHggc29saWQgIzk5ZjZlNDsgZGlzcGxheTogaW5saW5lLWJsb2NrOyBw"
    "YWRkaW5nOiAzcHggMTBweDsgYm9yZGVyLXJhZGl1czogOTk5cHg7IG1hcmdpbi1ib3R0b206IDEwcHg7IH0KICAucS10ZXh0IHsg"
    "Zm9udC1zaXplOiAxNnB4OyBmb250LXdlaWdodDogNjAwOyBtYXJnaW4tYm90dG9tOiAxNnB4OyBsaW5lLWhlaWdodDogMS41OyB9"
    "CiAgLm9wdGlvbnMgeyBkaXNwbGF5OiBmbGV4OyBmbGV4LWRpcmVjdGlvbjogY29sdW1uOyBnYXA6IDEwcHg7IH0KICAub3B0LWJ0"
    "biB7CiAgICB0ZXh0LWFsaWduOiBsZWZ0OyBwYWRkaW5nOiAxMnB4IDE0cHg7IGJvcmRlci1yYWRpdXM6IDExcHg7CiAgICBib3Jk"
    "ZXI6IDEuNXB4IHNvbGlkIHZhcigtLWJvcmRlcik7IGJhY2tncm91bmQ6ICNmZmY7IGN1cnNvcjogcG9pbnRlcjsgZm9udC1zaXpl"
    "OiAxNHB4OyB0cmFuc2l0aW9uOiAwLjE0czsKICB9CiAgLm9wdC1idG46aG92ZXIgeyBib3JkZXItY29sb3I6IHZhcigtLXRlYWwp"
    "OyBiYWNrZ3JvdW5kOiAjZjBmZGZhOyB9CiAgLm9wdC1idG4uc2VsZWN0ZWQgeyBib3JkZXItY29sb3I6IHZhcigtLW5hdnkpOyBi"
    "YWNrZ3JvdW5kOiAjZThmMGZlOyBmb250LXdlaWdodDogNjAwOyB9CiAgLnBhbGV0dGUgeyBkaXNwbGF5OiBmbGV4OyBmbGV4LXdy"
    "YXA6IHdyYXA7IGdhcDogNnB4OyBtYXJnaW4tdG9wOiAxNnB4OyBwYWRkaW5nLXRvcDogMTRweDsgYm9yZGVyLXRvcDogMXB4IHNv"
    "bGlkIHZhcigtLWJvcmRlcik7IH0KICAucC1kb3QgeyB3aWR0aDogMzJweDsgaGVpZ2h0OiAzMnB4OyBib3JkZXItcmFkaXVzOiA4"
    "cHg7IGJvcmRlcjogMXB4IHNvbGlkIHZhcigtLWJvcmRlcik7IGJhY2tncm91bmQ6ICNmZmY7IGZvbnQtc2l6ZTogMTJweDsgZm9u"
    "dC13ZWlnaHQ6IDYwMDsgY3Vyc29yOiBwb2ludGVyOyB9CiAgLnAtZG90LmFuc3dlcmVkIHsgYmFja2dyb3VuZDogdmFyKC0tZ3Jl"
    "ZW4tYmcpOyBib3JkZXItY29sb3I6ICM4NmVmYWM7IGNvbG9yOiB2YXIoLS1ncmVlbik7IH0KICAucC1kb3QuY3VycmVudCB7IGJh"
    "Y2tncm91bmQ6IHZhcigtLW5hdnkpOyBjb2xvcjogI2ZmZjsgYm9yZGVyLWNvbG9yOiB2YXIoLS1uYXZ5KTsgfQogIC5haS1ib3gg"
    "ewogICAgYmFja2dyb3VuZDogbGluZWFyLWdyYWRpZW50KDEzNWRlZywgI2YwZjlmZiwgI2YwZmRmYSk7CiAgICBib3JkZXI6IDFw"
    "eCBzb2xpZCAjYmFlNmZkOwogICAgYm9yZGVyLXJhZGl1czogMTJweDsKICAgIHBhZGRpbmc6IDE2cHg7CiAgICBtYXJnaW4tdG9w"
    "OiAxNnB4OwogIH0KICAuYWktYm94IGgzIHsgY29sb3I6IHZhcigtLW5hdnkpOyBmb250LXNpemU6IDE1cHg7IG1hcmdpbi1ib3R0"
    "b206IDhweDsgfQogIC5haS1ib3ggdWwgeyBwYWRkaW5nLWxlZnQ6IDE4cHg7IGZvbnQtc2l6ZTogMTMuNXB4OyBjb2xvcjogdmFy"
    "KC0tdGV4dCk7IH0KICAuYWktYm94IGxpIHsgbWFyZ2luLWJvdHRvbTogNnB4OyB9CiAgLmZvb3Rlci1hY3Rpb25zIHsgZGlzcGxh"
    "eTogZmxleDsgZmxleC13cmFwOiB3cmFwOyBqdXN0aWZ5LWNvbnRlbnQ6IHNwYWNlLWJldHdlZW47IGdhcDogMTBweDsgbWFyZ2lu"
    "LXRvcDogMThweDsgfQogIC5oaWRkZW4geyBkaXNwbGF5OiBub25lICFpbXBvcnRhbnQ7IH0KICBAbWVkaWEgKG1heC13aWR0aDog"
    "NjQwcHgpIHsKICAgIC50b3BiYXIgaDEgeyBmb250LXNpemU6IDE2cHg7IH0KICAgIC5jb250YWluZXIgeyBwYWRkaW5nOiAwIDEy"
    "cHg7IH0KICAgIC5jYXJkIHsgcGFkZGluZzogMTVweDsgfQogIH0KPC9zdHlsZT4KPC9oZWFkPgo8Ym9keT4KCjxoZWFkZXIgY2xh"
    "c3M9InRvcGJhciI+CiAgPGRpdiBjbGFzcz0idG9wYmFyLWlubmVyIj4KICAgIDxkaXYgY2xhc3M9ImJyYW5kIj4KICAgICAgPGgx"
    "PvCfj6sgTWFrdGFiIFJhaGJhcmxhcmkgV2ViIFBsYXRmb3JtYXNpPC9oMT4KICAgICAgPHA+S2FybWFuYSB0dW1hbmkg4oCiIEJv"
    "c2hxYXJ1diBzYWxvaGl5YXRpLCB0YWhsaWwgdmEgYXR0ZXN0YXRzaXlhIG5hdGlqYWxhcmk8L3A+CiAgICA8L2Rpdj4KICAgIDxk"
    "aXYgaWQ9InVzZXJQaWxsIiBjbGFzcz0idXNlci1waWxsIGhpZGRlbiI+CiAgICAgIDxzcGFuIGlkPSJ1c2VyTGFiZWwiPjwvc3Bh"
    "bj4KICAgICAgPGJ1dHRvbiBvbmNsaWNrPSJzaG93UmVnKCkiPlRhaHJpcmxhc2g8L2J1dHRvbj4KICAgIDwvZGl2PgogIDwvZGl2"
    "Pgo8L2hlYWRlcj4KCjxtYWluIGNsYXNzPSJjb250YWluZXIiPgogIDwhLS0gUkVHSVNUUkFUSU9OIC0tPgogIDxzZWN0aW9uIGlk"
    "PSJyZWdWaWV3IiBjbGFzcz0iY2FyZCI+CiAgICA8aDIgc3R5bGU9ImNvbG9yOnZhcigtLW5hdnkpO2ZvbnQtc2l6ZToyMHB4OyI+"
    "TWFrdGFiIHJhaGJhcmkgcm8neXhhdGRhbiBvJ3Rpc2hpPC9oMj4KICAgIDxwIHN0eWxlPSJjb2xvcjp2YXIoLS1tdXRlZCk7Zm9u"
    "dC1zaXplOjEzLjVweDttYXJnaW4tdG9wOjRweDsiPgogICAgICBNYWt0YWJpbmdpeiBibyd5aWNoYSBvJ3F1dmNoaSB2YSBvJ3Fp"
    "dHV2Y2hpIG5hdGlqYWxhcmluaSBrbydyaXNoIGhhbWRhIHJhaGJhcmxpayB0ZXN0bGFyaW5pIHRvcHNoaXJpc2ggdWNodW4gbWEn"
    "bHVtb3RsYXJpbmdpem5pIGtpcml0aW5nLgogICAgPC9wPgogICAgPGZvcm0gb25zdWJtaXQ9InN1Ym1pdFJlZyhldmVudCkiPgog"
    "ICAgICA8ZGl2IGNsYXNzPSJmb3JtLWdyaWQiPgogICAgICAgIDxkaXY+CiAgICAgICAgICA8bGFiZWwgZm9yPSJyZWdOYW1lIj5G"
    "LkkuU2guICh0bydsaXEpPC9sYWJlbD4KICAgICAgICAgIDxpbnB1dCBpZD0icmVnTmFtZSIgdHlwZT0idGV4dCIgcmVxdWlyZWQg"
    "cGxhY2Vob2xkZXI9Ik1hc2FsYW46IFJ1c3RhbW92IFNoZXJ6b2QgQWxpc2hlcm92aWNoIiBtaW5sZW5ndGg9IjQiPgogICAgICAg"
    "IDwvZGl2PgogICAgICAgIDxkaXY+CiAgICAgICAgICA8bGFiZWwgZm9yPSJyZWdTY2hvb2wiPlJhaGJhcmxpayBxaWxheW90Z2Fu"
    "IG1ha3RhYiAoMeKAkzMzKTwvbGFiZWw+CiAgICAgICAgICA8c2VsZWN0IGlkPSJyZWdTY2hvb2wiIHJlcXVpcmVkPjwvc2VsZWN0"
    "PgogICAgICAgIDwvZGl2PgogICAgICA8L2Rpdj4KICAgICAgPGRpdiBzdHlsZT0ibWFyZ2luLXRvcDoxNnB4OyI+CiAgICAgICAg"
    "PGJ1dHRvbiB0eXBlPSJzdWJtaXQiIGNsYXNzPSJidG4gYnRuLXByaW1hcnkiPuKchSBLYWJpbmV0Z2Ega2lyaXNoPC9idXR0b24+"
    "CiAgICAgIDwvZGl2PgogICAgPC9mb3JtPgogIDwvc2VjdGlvbj4KCiAgPCEtLSBIT01FIC0tPgogIDxzZWN0aW9uIGlkPSJob21l"
    "VmlldyIgY2xhc3M9ImhpZGRlbiI+CiAgICA8ZGl2IGNsYXNzPSJjYXJkIj4KICAgICAgPGgyIHN0eWxlPSJjb2xvcjp2YXIoLS1u"
    "YXZ5KTtmb250LXNpemU6MTlweDsiPk1ha3RhYiByYWhiYXJpIGJvc2hxYXJ1diBibydsaW1sYXJpPC9oMj4KICAgICAgPHAgc3R5"
    "bGU9ImNvbG9yOnZhcigtLW11dGVkKTtmb250LXNpemU6MTNweDttYXJnaW4tdG9wOjNweDsiPgogICAgICAgIE11YXNzYXNhOiA8"
    "c3Ryb25nIGlkPSJob21lU2Nob29sTmFtZSI+PC9zdHJvbmc+IOKAoiBIYXIgYmlyIHJhaGJhciB1Y2h1biBzYXZvbGxhciB0YWty"
    "b3JsYW5tYXlkaWdhbiBhbG9oaWRhIHRvJ3BsYW1kYSBiZXJpbGFkaS4KICAgICAgPC9wPgoKICAgICAgPGRpdiBjbGFzcz0iaGVy"
    "by1ncmlkIj4KICAgICAgICA8YnV0dG9uIGNsYXNzPSJtb2RlLWJ0biIgb25jbGljaz0ic3RhcnREaXJlY3RvclRlc3QoJ2xlYWRl"
    "cnNoaXAnKSI+CiAgICAgICAgICA8c3BhbiBjbGFzcz0ibW9kZS1pY29uIj7wn5OLPC9zcGFuPgogICAgICAgICAgPHNwYW4gY2xh"
    "c3M9Im1vZGUtdGl0bGUiPk1ha3RhYiByYWhiYXJpIHRlc3RpICg0MCB0YSBzYXZvbCk8L3NwYW4+CiAgICAgICAgICA8c3BhbiBj"
    "bGFzcz0ibW9kZS1tZXRhIj5UYSdsaW0gc2lmYXRpLCBQcmV6aWRlbnQgcWFyb3IgdmEgZmFybW9ubGFyaSwgaXNsb2hvdGxhciwg"
    "cGVkYWdvZ2lrYS1wc2l4b2xvZ2l5YSB2YSBtdW9tYWxhIG1hZGFuaXlhdGkuIDIuNSBiYWxsIMOXIDQwID0gMTAwIGJhbGwuPC9z"
    "cGFuPgogICAgICAgICAgPHNwYW4gY2xhc3M9Im1vZGUtdGFnIj40MCBzYXZvbCDigKIgMTAwIGJhbGw8L3NwYW4+CiAgICAgICAg"
    "PC9idXR0b24+CgogICAgICAgIDxidXR0b24gY2xhc3M9Im1vZGUtYnRuIiBvbmNsaWNrPSJzdGFydERpcmVjdG9yVGVzdCgnc2l0"
    "dWF0aW9ucycpIj4KICAgICAgICAgIDxzcGFuIGNsYXNzPSJtb2RlLWljb24iPvCfpJY8L3NwYW4+CiAgICAgICAgICA8c3BhbiBj"
    "bGFzcz0ibW9kZS10aXRsZSI+TWFrdGFiZGEgbXVhbW1vbGkgdmF6aXlhdCB0ZXN0aTwvc3Bhbj4KICAgICAgICAgIDxzcGFuIGNs"
    "YXNzPSJtb2RlLW1ldGEiPjE1IHRhIGFtYWxpeSBib3NocWFydXYga2V5c2kuIFlha3VuZGEgQUkgcmFoYmFyIHNhbG9oaXlhdGkg"
    "dGFobGlsaSB2YSBrb21wZXRlbnNpeWFsYXIgZGlhZ3JhbW1hc2kgdGFxZGltIGV0aWxhZGkuPC9zcGFuPgogICAgICAgICAgPHNw"
    "YW4gY2xhc3M9Im1vZGUtdGFnIj4xNSBzYXZvbCDigKIgQUkgdGFobGlsPC9zcGFuPgogICAgICAgIDwvYnV0dG9uPgoKICAgICAg"
    "ICA8YnV0dG9uIGNsYXNzPSJtb2RlLWJ0biIgb25jbGljaz0ib3BlblNjaG9vbFJlc3VsdHMoKSI+CiAgICAgICAgICA8c3BhbiBj"
    "bGFzcz0ibW9kZS1pY29uIj7wn5GlPC9zcGFuPgogICAgICAgICAgPHNwYW4gY2xhc3M9Im1vZGUtdGl0bGUiPk8ncXV2Y2hpIHZh"
    "IG8ncWl0dXZjaGkgbmF0aWphbGFyaTwvc3Bhbj4KICAgICAgICAgIDxzcGFuIGNsYXNzPSJtb2RlLW1ldGEiPkJvdGRhbiBybyd5"
    "eGF0ZGFuIG8ndGdhbiBtYWt0YWIgbydxdXZjaGlsYXJpIHZhIHBlZGFnb2dsYXIgd2ViIHBsYXRmb3JtYXNpZGFuIG8ncWl0dXZj"
    "aGlsYXIgbmF0aWphbGFyaS48L3NwYW4+CiAgICAgICAgICA8c3BhbiBjbGFzcz0ibW9kZS10YWciPkpvbmxpIGphZHZhbCB2YSBk"
    "aWFncmFtbWE8L3NwYW4+CiAgICAgICAgPC9idXR0b24+CgogICAgICAgIDxidXR0b24gY2xhc3M9Im1vZGUtYnRuIGdvbGQtY2Fy"
    "ZCIgb25jbGljaz0ib3BlblJlc3VsdHMyMDI2KCkiPgogICAgICAgICAgPHNwYW4gY2xhc3M9Im1vZGUtaWNvbiI+8J+Tijwvc3Bh"
    "bj4KICAgICAgICAgIDxzcGFuIGNsYXNzPSJtb2RlLXRpdGxlIj5QZWRhZ29nbGFyIGF0dGVzdGF0c2l5YXNpIG5hdGlqYWxhcmkg"
    "KDIwMjYpPC9zcGFuPgogICAgICAgICAgPHNwYW4gY2xhc3M9Im1vZGUtbWV0YSI+MjAyNi15aWwgYmFob3JnaSBhdHRlc3RhdHNp"
    "eWEgKDMzIG1ha3RhYiwgNzU1IHBlZGFnb2cpIHZhIDg2KyBiYWxsIG9sZ2FuIDM4IG5hZmFyIG8ncWl0dXZjaGkgcm8neXhhdGku"
    "PC9zcGFuPgogICAgICAgICAgPHNwYW4gY2xhc3M9Im1vZGUtdGFnIj5EaWFncmFtbWEgdmEgamFkdmFsPC9zcGFuPgogICAgICAg"
    "IDwvYnV0dG9uPgogICAgICA8L2Rpdj4KICAgIDwvZGl2PgogIDwvc2VjdGlvbj4KCiAgPCEtLSBRVUlaIFZJRVcgLS0+CiAgPHNl"
    "Y3Rpb24gaWQ9InF1aXpWaWV3IiBjbGFzcz0iY2FyZCBoaWRkZW4iPgogICAgPGRpdiBjbGFzcz0icXVpei1oZWFkZXIiPgogICAg"
    "ICA8ZGl2PgogICAgICAgIDxoMiBpZD0icXVpelRpdGxlIiBzdHlsZT0iZm9udC1zaXplOjE3cHg7Y29sb3I6dmFyKC0tbmF2eSk7"
    "Ij48L2gyPgogICAgICAgIDxkaXYgaWQ9InF1aXpTdWIiIHN0eWxlPSJmb250LXNpemU6MTIuNXB4O2NvbG9yOnZhcigtLW11dGVk"
    "KTsiPjwvZGl2PgogICAgICA8L2Rpdj4KICAgICAgPGRpdiBzdHlsZT0iZGlzcGxheTpmbGV4O2FsaWduLWl0ZW1zOmNlbnRlcjtn"
    "YXA6MTBweDsiPgogICAgICAgIDxkaXYgaWQ9InF1aXpUaW1lciIgY2xhc3M9InRpbWVyLWJveCI+MDA6MDA8L2Rpdj4KICAgICAg"
    "ICA8YnV0dG9uIGNsYXNzPSJidG4gYnRuLWRhbmdlciIgb25jbGljaz0iY29uZmlybUZpbmlzaCgpIj7wn5uRIFlha3VubGFzaDwv"
    "YnV0dG9uPgogICAgICA8L2Rpdj4KICAgIDwvZGl2PgogICAgPGRpdiBjbGFzcz0icHJvZ3Jlc3MtYmFyIj48ZGl2IGlkPSJxdWl6"
    "UHJvZ3Jlc3MiIGNsYXNzPSJwcm9ncmVzcy1maWxsIiBzdHlsZT0id2lkdGg6MCUiPjwvZGl2PjwvZGl2PgogICAgPGRpdiBpZD0i"
    "cXVlc3Rpb25BcmVhIj48L2Rpdj4KICAgIDxkaXYgY2xhc3M9ImZvb3Rlci1hY3Rpb25zIj4KICAgICAgPGJ1dHRvbiBjbGFzcz0i"
    "YnRuIGJ0bi1zZWNvbmRhcnkiIG9uY2xpY2s9Im5hdlEoLTEpIiBpZD0icHJldkJ0biI+4qyF77iPIE9sZGluZ2k8L2J1dHRvbj4K"
    "ICAgICAgPGRpdiBzdHlsZT0iZGlzcGxheTpmbGV4O2dhcDo4cHg7Ij4KICAgICAgICA8YnV0dG9uIGNsYXNzPSJidG4gYnRuLXNl"
    "Y29uZGFyeSIgb25jbGljaz0ibmF2USgxKSIgaWQ9Im5leHRCdG4iPktleWluZ2kg4p6h77iPPC9idXR0b24+CiAgICAgICAgPGJ1"
    "dHRvbiBjbGFzcz0iYnRuIGJ0bi1zdWNjZXNzIiBvbmNsaWNrPSJjb25maXJtRmluaXNoKCkiPuKchSBUZXN0bmkgeWFrdW5sYXNo"
    "PC9idXR0b24+CiAgICAgIDwvZGl2PgogICAgPC9kaXY+CiAgICA8ZGl2IGlkPSJwYWxldHRlIiBjbGFzcz0icGFsZXR0ZSI+PC9k"
    "aXY+CiAgPC9zZWN0aW9uPgoKICA8IS0tIFNVTU1BUlkgJiBBSSBBTkFMWVNJUyAtLT4KICA8c2VjdGlvbiBpZD0ic3VtbWFyeVZp"
    "ZXciIGNsYXNzPSJjYXJkIGhpZGRlbiI+PC9zZWN0aW9uPgoKICA8IS0tIFNDSE9PTCBTVFVERU5UICYgVEVBQ0hFUiBSRVNVTFRT"
    "IC0tPgogIDxzZWN0aW9uIGlkPSJzY2hvb2xSZXN1bHRzVmlldyIgY2xhc3M9ImhpZGRlbiI+CiAgICA8ZGl2IGNsYXNzPSJjYXJk"
    "Ij4KICAgICAgPGRpdiBzdHlsZT0iZGlzcGxheTpmbGV4O2ZsZXgtd3JhcDp3cmFwO2p1c3RpZnktY29udGVudDpzcGFjZS1iZXR3"
    "ZWVuO2FsaWduLWl0ZW1zOmNlbnRlcjtnYXA6MTJweDttYXJnaW4tYm90dG9tOjE0cHg7Ij4KICAgICAgICA8ZGl2PgogICAgICAg"
    "ICAgPGgyIHN0eWxlPSJjb2xvcjp2YXIoLS1uYXZ5KTtmb250LXNpemU6MTlweDsiPvCfkaUgTydxdXZjaGkgdmEgbydxaXR1dmNo"
    "aSBuYXRpamFsYXJpPC9oMj4KICAgICAgICAgIDxwIGlkPSJyZXNTdGF0dXNOb3RlIiBzdHlsZT0iY29sb3I6dmFyKC0tbXV0ZWQp"
    "O2ZvbnQtc2l6ZToxMi41cHg7bWFyZ2luLXRvcDoycHg7Ij48L3A+CiAgICAgICAgPC9kaXY+CiAgICAgICAgPGJ1dHRvbiBjbGFz"
    "cz0iYnRuIGJ0bi1zZWNvbmRhcnkiIG9uY2xpY2s9InNob3dIb21lKCkiPuKshe+4jyBCb3NoIG1lbnl1PC9idXR0b24+CiAgICAg"
    "IDwvZGl2PgoKICAgICAgPGRpdiBzdHlsZT0iZGlzcGxheTpmbGV4O2ZsZXgtd3JhcDp3cmFwO2dhcDoxMHB4O21hcmdpbi1ib3R0"
    "b206MTRweDthbGlnbi1pdGVtczpjZW50ZXI7Ij4KICAgICAgICA8c2VsZWN0IGlkPSJyZXNTY2hvb2xTY29wZSIgc3R5bGU9Im1h"
    "eC13aWR0aDoyNDBweDsiIG9uY2hhbmdlPSJsb2FkU2Nob29sUmVzdWx0cygpIj4KICAgICAgICAgIDxvcHRpb24gdmFsdWU9Im1p"
    "bmUiPk1lbmluZyBtYWt0YWJpbTwvb3B0aW9uPgogICAgICAgICAgPG9wdGlvbiB2YWx1ZT0iQmFyY2hhc2kiPkJhcmNoYSBtYWt0"
    "YWJsYXIgKDHigJMzMyk8L29wdGlvbj4KICAgICAgICA8L3NlbGVjdD4KICAgICAgICA8ZGl2IGNsYXNzPSJuYXYtdGFicyIgc3R5"
    "bGU9Im1hcmdpbi1ib3R0b206MDsiPgogICAgICAgICAgPGJ1dHRvbiBjbGFzcz0idGFiLWJ0biBhY3RpdmUiIGlkPSJydEFsbCIg"
    "b25jbGljaz0ic2V0UmVzUm9sZSgnYWxsJykiPkJhcmNoYXNpPC9idXR0b24+CiAgICAgICAgICA8YnV0dG9uIGNsYXNzPSJ0YWIt"
    "YnRuIiBpZD0icnRTdHUiIG9uY2xpY2s9InNldFJlc1JvbGUoJ29xdXZjaGknKSI+8J+OkyBPJ3F1dmNoaWxhciAoQm90KTwvYnV0"
    "dG9uPgogICAgICAgICAgPGJ1dHRvbiBjbGFzcz0idGFiLWJ0biIgaWQ9InJ0VGVhIiBvbmNsaWNrPSJzZXRSZXNSb2xlKCdvcWl0"
    "dXZjaGknKSI+8J+RqOKAjfCfj6sgTydxaXR1dmNoaWxhciAoV2ViKTwvYnV0dG9uPgogICAgICAgIDwvZGl2PgogICAgICAgIDxp"
    "bnB1dCBpZD0icmVzU2VhcmNoIiB0eXBlPSJ0ZXh0IiBwbGFjZWhvbGRlcj0iSXNtIHlva2kgZmFuIHFpZGlyaXNoLi4uIiBzdHls"
    "ZT0ibWF4LXdpZHRoOjI1MHB4OyIgb25pbnB1dD0icmVuZGVyQ29tYmluZWRUYWJsZSgpIj4KICAgICAgPC9kaXY+CgogICAgICA8"
    "ZGl2IGlkPSJjb21iaW5lZEtwaXMiIGNsYXNzPSJrcGktcm93Ij48L2Rpdj4KICAgICAgPGRpdiBjbGFzcz0iY2hhcnQtZ3JpZCI+"
    "CiAgICAgICAgPGRpdiBjbGFzcz0iY2hhcnQtYm94Ij4KICAgICAgICAgIDxoMz5Sb2xsYXIgYm8neWljaGEgbydydGFjaGEgZm9p"
    "eiBuYXRpamE8L2gzPgogICAgICAgICAgPGNhbnZhcyBpZD0icm9sZUF2Z0NoYXJ0IiB3aWR0aD0iNDYwIiBoZWlnaHQ9IjIzMCIg"
    "c3R5bGU9IndpZHRoOjEwMCU7aGVpZ2h0OmF1dG87Ij48L2NhbnZhcz4KICAgICAgICA8L2Rpdj4KICAgICAgICA8ZGl2IGNsYXNz"
    "PSJjaGFydC1ib3giPgogICAgICAgICAgPGgzPlRlc3QgbmF0aWphbGFyaSB0YXFzaW1vdGk8L2gzPgogICAgICAgICAgPGNhbnZh"
    "cyBpZD0icmVzRGlzdENoYXJ0IiB3aWR0aD0iNDYwIiBoZWlnaHQ9IjIzMCIgc3R5bGU9IndpZHRoOjEwMCU7aGVpZ2h0OmF1dG87"
    "Ij48L2NhbnZhcz4KICAgICAgICA8L2Rpdj4KICAgICAgPC9kaXY+CgogICAgICA8ZGl2IGNsYXNzPSJ0YWJsZS13cmFwIiBzdHls"
    "ZT0ibWF4LWhlaWdodDo0ODBweDtvdmVyZmxvdy15OmF1dG87Ij4KICAgICAgICA8dGFibGUgaWQ9ImNvbWJpbmVkVGFibGUiPgog"
    "ICAgICAgICAgPHRoZWFkPgogICAgICAgICAgICA8dHI+CiAgICAgICAgICAgICAgPHRoPklzbS1mYW1pbGl5YTwvdGg+PHRoPlJv"
    "bDwvdGg+PHRoPk1ha3RhYjwvdGg+PHRoPkZhbjwvdGg+PHRoPkJvJ2xpbTwvdGg+CiAgICAgICAgICAgICAgPHRoPlRvJ2cncmk8"
    "L3RoPjx0aD5CYWxsPC90aD48dGg+Rm9pejwvdGg+PHRoPlNhbmE8L3RoPgogICAgICAgICAgICA8L3RyPgogICAgICAgICAgPC90"
    "aGVhZD4KICAgICAgICAgIDx0Ym9keT48L3Rib2R5PgogICAgICAgIDwvdGFibGU+CiAgICAgIDwvZGl2PgogICAgPC9kaXY+CiAg"
    "PC9zZWN0aW9uPgoKICA8IS0tIDIwMjYgQVRURVNUQVRJT04gUkVTVUxUUyAtLT4KICA8c2VjdGlvbiBpZD0icmVzdWx0czIwMjZW"
    "aWV3IiBjbGFzcz0iaGlkZGVuIj4KICAgIDxkaXYgY2xhc3M9ImNhcmQiPgogICAgICA8ZGl2IHN0eWxlPSJkaXNwbGF5OmZsZXg7"
    "ZmxleC13cmFwOndyYXA7anVzdGlmeS1jb250ZW50OnNwYWNlLWJldHdlZW47YWxpZ24taXRlbXM6Y2VudGVyO2dhcDoxMnB4O21h"
    "cmdpbi1ib3R0b206MTRweDsiPgogICAgICAgIDxkaXY+CiAgICAgICAgICA8aDIgc3R5bGU9ImNvbG9yOnZhcigtLW5hdnkpO2Zv"
    "bnQtc2l6ZToxOXB4OyI+8J+TiiAyMDI2LXlpbCBwZWRhZ29nbGFyIGF0dGVzdGF0c2l5YXNpIG5hdGlqYWxhcmk8L2gyPgogICAg"
    "ICAgICAgPHAgaWQ9Im9yZGVyUmVmVGV4dCIgc3R5bGU9ImNvbG9yOnZhcigtLW11dGVkKTtmb250LXNpemU6MTIuNXB4O21hcmdp"
    "bi10b3A6MnB4OyI+PC9wPgogICAgICAgIDwvZGl2PgogICAgICAgIDxidXR0b24gY2xhc3M9ImJ0biBidG4tc2Vjb25kYXJ5IiBv"
    "bmNsaWNrPSJzaG93SG9tZSgpIj7irIXvuI8gQm9zaCBtZW55dTwvYnV0dG9uPgogICAgICA8L2Rpdj4KCiAgICAgIDxkaXYgY2xh"
    "c3M9Im5hdi10YWJzIj4KICAgICAgICA8YnV0dG9uIGNsYXNzPSJ0YWItYnRuIGFjdGl2ZSIgaWQ9InRhYlNwcmluZyIgb25jbGlj"
    "az0ic3dpdGNoMjAyNlRhYignc3ByaW5nJykiPvCfj6sgMeKAkzMzIE1ha3RhYmxhciAoQmFob3JnaSAyMDI2KTwvYnV0dG9uPgog"
    "ICAgICAgIDxidXR0b24gY2xhc3M9InRhYi1idG4iIGlkPSJ0YWJIaWdoIiBvbmNsaWNrPSJzd2l0Y2gyMDI2VGFiKCdoaWdoJyki"
    "PvCfj4YgODYrIGJhbGwgb2xnYW4gbydxaXR1dmNoaWxhciAoMzggbmFmYXIpPC9idXR0b24+CiAgICAgIDwvZGl2PgoKICAgICAg"
    "PGRpdiBpZD0ic3ByaW5nUGFuZWwiPgogICAgICAgIDxkaXYgaWQ9InNwcmluZ0twaXMiIGNsYXNzPSJrcGktcm93Ij48L2Rpdj4K"
    "ICAgICAgICA8ZGl2IGNsYXNzPSJjaGFydC1ncmlkIj4KICAgICAgICAgIDxkaXYgY2xhc3M9ImNoYXJ0LWJveCI+CiAgICAgICAg"
    "ICAgIDxoMz5UdW1hbiBibyd5aWNoYSB0b2lmYWxhciB0YXFzaW1vdGkgKDc1NSBpc2h0aXJva2NoaSk8L2gzPgogICAgICAgICAg"
    "ICA8Y2FudmFzIGlkPSJkb251dENoYXJ0IiB3aWR0aD0iNDYwIiBoZWlnaHQ9IjI2MCIgc3R5bGU9IndpZHRoOjEwMCU7aGVpZ2h0"
    "OmF1dG87Ij48L2NhbnZhcz4KICAgICAgICAgIDwvZGl2PgogICAgICAgICAgPGRpdiBjbGFzcz0iY2hhcnQtYm94Ij4KICAgICAg"
    "ICAgICAgPGgzPlRPUC0xMCBtYWt0YWJsYXIgKE9saXkgKyAxLXRvaWZhKTwvaDM+CiAgICAgICAgICAgIDxjYW52YXMgaWQ9InRv"
    "cFNjaG9vbHNDaGFydCIgd2lkdGg9IjQ2MCIgaGVpZ2h0PSIyNjAiIHN0eWxlPSJ3aWR0aDoxMDAlO2hlaWdodDphdXRvOyI+PC9j"
    "YW52YXM+CiAgICAgICAgICA8L2Rpdj4KICAgICAgICA8L2Rpdj4KICAgICAgICA8aW5wdXQgaWQ9InNwcmluZ1NlYXJjaCIgdHlw"
    "ZT0idGV4dCIgcGxhY2Vob2xkZXI9Ik1ha3RhYiBxaWRpcmlzaC4uLiIgc3R5bGU9Im1heC13aWR0aDoyODBweDttYXJnaW4tYm90"
    "dG9tOjEwcHg7IiBvbmlucHV0PSJyZW5kZXJTcHJpbmdUYWJsZSgpIj4KICAgICAgICA8ZGl2IGNsYXNzPSJ0YWJsZS13cmFwIiBz"
    "dHlsZT0ibWF4LWhlaWdodDo1MDBweDtvdmVyZmxvdy15OmF1dG87Ij4KICAgICAgICAgIDx0YWJsZSBpZD0ic3ByaW5nVGFibGUi"
    "PgogICAgICAgICAgICA8dGhlYWQ+CiAgICAgICAgICAgICAgPHRyPgogICAgICAgICAgICAgICAgPHRoPuKEljwvdGg+PHRoPk1h"
    "a3RhYjwvdGg+PHRoPklzaHRpcm9rIGV0Z2FuPC90aD48dGg+TWFqYnVyaXk8L3RoPjx0aD5OYXZiLiB0YXNocWFyaTwvdGg+CiAg"
    "ICAgICAgICAgICAgICA8dGg+Tyd0YSBvbG1hZ2FuPC90aD48dGg+T2xpeTwvdGg+PHRoPjEtdG9pZmE8L3RoPjx0aD4yLXRvaWZh"
    "PC90aD4KICAgICAgICAgICAgICAgIDx0aD5NdXRheGFzc2lzPC90aD48dGg+TG95aXEgZW1hczwvdGg+PHRoPk9saXkgbWEnbHVt"
    "b3RzaXo8L3RoPjx0aD5VenJsaTwvdGg+CiAgICAgICAgICAgICAgPC90cj4KICAgICAgICAgICAgPC90aGVhZD4KICAgICAgICAg"
    "ICAgPHRib2R5PjwvdGJvZHk+CiAgICAgICAgICA8L3RhYmxlPgogICAgICAgIDwvZGl2PgogICAgICA8L2Rpdj4KCiAgICAgIDxk"
    "aXYgaWQ9ImhpZ2hQYW5lbCIgY2xhc3M9ImhpZGRlbiI+CiAgICAgICAgPGRpdiBjbGFzcz0iY2hhcnQtZ3JpZCI+CiAgICAgICAg"
    "ICA8ZGl2IGNsYXNzPSJjaGFydC1ib3giPgogICAgICAgICAgICA8aDM+ODYrIGJhbGwg4oCUIGZhbmxhciBrZXNpbWlkYTwvaDM+"
    "CiAgICAgICAgICAgIDxjYW52YXMgaWQ9ImhpZ2hTdWJqQ2hhcnQiIHdpZHRoPSI0NjAiIGhlaWdodD0iMjYwIiBzdHlsZT0id2lk"
    "dGg6MTAwJTtoZWlnaHQ6YXV0bzsiPjwvY2FudmFzPgogICAgICAgICAgPC9kaXY+CiAgICAgICAgICA8ZGl2IGNsYXNzPSJjaGFy"
    "dC1ib3giPgogICAgICAgICAgICA8aDM+ODYrIGJhbGwg4oCUIGJhbGxhciBibyd5aWNoYTwvaDM+CiAgICAgICAgICAgIDxjYW52"
    "YXMgaWQ9ImhpZ2hTY29yZUNoYXJ0IiB3aWR0aD0iNDYwIiBoZWlnaHQ9IjI2MCIgc3R5bGU9IndpZHRoOjEwMCU7aGVpZ2h0OmF1"
    "dG87Ij48L2NhbnZhcz4KICAgICAgICAgIDwvZGl2PgogICAgICAgIDwvZGl2PgogICAgICAgIDxkaXYgc3R5bGU9ImRpc3BsYXk6"
    "ZmxleDtnYXA6MTBweDttYXJnaW4tYm90dG9tOjEwcHg7ZmxleC13cmFwOndyYXA7Ij4KICAgICAgICAgIDxpbnB1dCBpZD0iaGln"
    "aFNlYXJjaCIgdHlwZT0idGV4dCIgcGxhY2Vob2xkZXI9IkYuSS5TaC4sIG1ha3RhYiB5b2tpIGZhbi4uLiIgc3R5bGU9Im1heC13"
    "aWR0aDozMDBweDsiIG9uaW5wdXQ9InJlbmRlckhpZ2hUYWJsZSgpIj4KICAgICAgICAgIDxzZWxlY3QgaWQ9ImhpZ2hTdWJqRmls"
    "dGVyIiBzdHlsZT0ibWF4LXdpZHRoOjI2MHB4OyIgb25jaGFuZ2U9InJlbmRlckhpZ2hUYWJsZSgpIj48b3B0aW9uIHZhbHVlPSIi"
    "PkJhcmNoYSBmYW5sYXI8L29wdGlvbj48L3NlbGVjdD4KICAgICAgICA8L2Rpdj4KICAgICAgICA8ZGl2IGNsYXNzPSJ0YWJsZS13"
    "cmFwIiBzdHlsZT0ibWF4LWhlaWdodDo1MDBweDtvdmVyZmxvdy15OmF1dG87Ij4KICAgICAgICAgIDx0YWJsZSBpZD0iaGlnaFRh"
    "YmxlIj4KICAgICAgICAgICAgPHRoZWFkPgogICAgICAgICAgICAgIDx0cj4KICAgICAgICAgICAgICAgIDx0aD5UL1I8L3RoPjx0"
    "aD5GLkkuU2guPC90aD48dGg+TXVhc3Nhc2E8L3RoPjx0aD5GYW48L3RoPjx0aD5CYWxsPC90aD4KICAgICAgICAgICAgICAgIDx0"
    "aD5Ub2lmYTwvdGg+PHRoPlNlcnRpZmlrYXQ8L3RoPjx0aD5EYXZyPC90aD4KICAgICAgICAgICAgICA8L3RyPgogICAgICAgICAg"
    "ICA8L3RoZWFkPgogICAgICAgICAgICA8dGJvZHk+PC90Ym9keT4KICAgICAgICAgIDwvdGFibGU+CiAgICAgICAgPC9kaXY+CiAg"
    "ICAgIDwvZGl2PgogICAgPC9kaXY+CiAgPC9zZWN0aW9uPgo8L21haW4+Cgo8c2NyaXB0Pgpjb25zdCBFTUJFRERFRF9BVFRFU1RB"
    "VElPTiA9IHsidGl0bGUiOiAiS2FybWFuYSB0dW1hbmkgMjAyNi15aWwgYmFob3JnaSBwZWRhZ29nbGFyIGF0dGVzdGF0c2l5YXNp"
    "IG5hdGlqYWxhcmkiLCAib3JkZXJfcmVmIjogIk8nemJla2lzdG9uIFJlc3B1Ymxpa2FzaSBNYWt0YWJnYWNoYSB2YSBtYWt0YWIg"
    "dGEnbGltaSB2YXppcmxpZ2luaW5nIDIwMjYteWlsIDE2LWl5dW5kYWdpIDIxMy1zb24gYnV5cnVnJ2lnYSAxMS1JTE9WQSIsICJ0"
    "b3RhbHMiOiB7InBhcnRpY2lwYW50cyI6IDc1NSwgIm1hbmRhdG9yeSI6IDg1LCAiZXh0cmFvcmRpbmFyeSI6IDY3MCwgImV4dHJh"
    "X2ZhaWxlZCI6IDM1MCwgIm9saXkiOiA3OSwgImJpcmluY2hpIjogMTI5LCAiaWtraW5jaGkiOiAxNDksICJtdXRheGFzc2lzIjog"
    "MzQsICJub3RfZml0IjogMTEsICJub19kZWdyZWVfbm90X2ZpdCI6IDUsICJleGN1c2VkX2Fic2VudCI6IDE4fSwgInNjaG9vbHMi"
    "OiBbeyJudW0iOiAxLCAic2Nob29sIjogIjEtbWFrdGFiIiwgInJhd19uYW1lIjogIjEt0LzQsNC60YLQsNCxIiwgInBhcnRpY2lw"
    "YW50cyI6IDIyLCAibWFuZGF0b3J5IjogNCwgImV4dHJhb3JkaW5hcnkiOiAxOCwgImV4dHJhX2ZhaWxlZCI6IDEyLCAib2xpeSI6"
    "IDEsICJiaXJpbmNoaSI6IDAsICJpa2tpbmNoaSI6IDYsICJtdXRheGFzc2lzIjogMywgIm5vdF9maXQiOiAwLCAibm9fZGVncmVl"
    "X25vdF9maXQiOiAwLCAiZXhjdXNlZF9hYnNlbnQiOiAwfSwgeyJudW0iOiAyLCAic2Nob29sIjogIjItQUZDSE8nSU0iLCAicmF3"
    "X25hbWUiOiAiMi3QkNCk0KfQjtCY0JwiLCAicGFydGljaXBhbnRzIjogNDcsICJtYW5kYXRvcnkiOiA0LCAiZXh0cmFvcmRpbmFy"
    "eSI6IDQzLCAiZXh0cmFfZmFpbGVkIjogMjMsICJvbGl5IjogNiwgImJpcmluY2hpIjogNiwgImlra2luY2hpIjogMTEsICJtdXRh"
    "eGFzc2lzIjogMCwgIm5vdF9maXQiOiAxLCAibm9fZGVncmVlX25vdF9maXQiOiAwLCAiZXhjdXNlZF9hYnNlbnQiOiAzfSwgeyJu"
    "dW0iOiAzLCAic2Nob29sIjogIjMtbWFrdGFiIiwgInJhd19uYW1lIjogIjMt0LzQsNC60YLQsNCxIiwgInBhcnRpY2lwYW50cyI6"
    "IDMzLCAibWFuZGF0b3J5IjogMSwgImV4dHJhb3JkaW5hcnkiOiAzMiwgImV4dHJhX2ZhaWxlZCI6IDE3LCAib2xpeSI6IDIsICJi"
    "aXJpbmNoaSI6IDMsICJpa2tpbmNoaSI6IDcsICJtdXRheGFzc2lzIjogMCwgIm5vdF9maXQiOiAwLCAibm9fZGVncmVlX25vdF9m"
    "aXQiOiAwLCAiZXhjdXNlZF9hYnNlbnQiOiAxfSwgeyJudW0iOiA0LCAic2Nob29sIjogIjQtbWFrdGFiIiwgInJhd19uYW1lIjog"
    "IjQt0LzQsNC60YLQsNCxIiwgInBhcnRpY2lwYW50cyI6IDMwLCAibWFuZGF0b3J5IjogNSwgImV4dHJhb3JkaW5hcnkiOiAyNSwg"
    "ImV4dHJhX2ZhaWxlZCI6IDEyLCAib2xpeSI6IDksICJiaXJpbmNoaSI6IDMsICJpa2tpbmNoaSI6IDQsICJtdXRheGFzc2lzIjog"
    "MCwgIm5vdF9maXQiOiAyLCAibm9fZGVncmVlX25vdF9maXQiOiAwLCAiZXhjdXNlZF9hYnNlbnQiOiAyfSwgeyJudW0iOiA1LCAi"
    "c2Nob29sIjogIjUtbWFrdGFiIiwgInJhd19uYW1lIjogIjUt0LzQsNC60YLQsNCxIiwgInBhcnRpY2lwYW50cyI6IDM0LCAibWFu"
    "ZGF0b3J5IjogNCwgImV4dHJhb3JkaW5hcnkiOiAzMCwgImV4dHJhX2ZhaWxlZCI6IDE2LCAib2xpeSI6IDEsICJiaXJpbmNoaSI6"
    "IDcsICJpa2tpbmNoaSI6IDksICJtdXRheGFzc2lzIjogMSwgIm5vdF9maXQiOiAxLCAibm9fZGVncmVlX25vdF9maXQiOiAwLCAi"
    "ZXhjdXNlZF9hYnNlbnQiOiAxfSwgeyJudW0iOiA2LCAic2Nob29sIjogIjYtbWFrdGFiIiwgInJhd19uYW1lIjogIjYtINC80LDQ"
    "utGC0LDQsSIsICJwYXJ0aWNpcGFudHMiOiAyOCwgIm1hbmRhdG9yeSI6IDEsICJleHRyYW9yZGluYXJ5IjogMjcsICJleHRyYV9m"
    "YWlsZWQiOiAxNywgIm9saXkiOiAyLCAiYmlyaW5jaGkiOiA1LCAiaWtraW5jaGkiOiA3LCAibXV0YXhhc3NpcyI6IDEsICJub3Rf"
    "Zml0IjogMCwgIm5vX2RlZ3JlZV9ub3RfZml0IjogMCwgImV4Y3VzZWRfYWJzZW50IjogMH0sIHsibnVtIjogNywgInNjaG9vbCI6"
    "ICI3LW1ha3RhYiIsICJyYXdfbmFtZSI6ICI3LdC80LDQutGC0LDQsSIsICJwYXJ0aWNpcGFudHMiOiAyNCwgIm1hbmRhdG9yeSI6"
    "IDQsICJleHRyYW9yZGluYXJ5IjogMjAsICJleHRyYV9mYWlsZWQiOiAxMSwgIm9saXkiOiA1LCAiYmlyaW5jaGkiOiAzLCAiaWtr"
    "aW5jaGkiOiA2LCAibXV0YXhhc3NpcyI6IDAsICJub3RfZml0IjogMCwgIm5vX2RlZ3JlZV9ub3RfZml0IjogMCwgImV4Y3VzZWRf"
    "YWJzZW50IjogMn0sIHsibnVtIjogOCwgInNjaG9vbCI6ICI4LW1ha3RhYiIsICJyYXdfbmFtZSI6ICI4LdC80LDQutGC0LDQsSIs"
    "ICJwYXJ0aWNpcGFudHMiOiAzNSwgIm1hbmRhdG9yeSI6IDYsICJleHRyYW9yZGluYXJ5IjogMjksICJleHRyYV9mYWlsZWQiOiAx"
    "NSwgIm9saXkiOiA1LCAiYmlyaW5jaGkiOiA2LCAiaWtraW5jaGkiOiA4LCAibXV0YXhhc3NpcyI6IDAsICJub3RfZml0IjogMSwg"
    "Im5vX2RlZ3JlZV9ub3RfZml0IjogMCwgImV4Y3VzZWRfYWJzZW50IjogMX0sIHsibnVtIjogOSwgInNjaG9vbCI6ICI5LW1ha3Rh"
    "YiIsICJyYXdfbmFtZSI6ICI5LdC80LDQutGC0LDQsSIsICJwYXJ0aWNpcGFudHMiOiAxNCwgIm1hbmRhdG9yeSI6IDYsICJleHRy"
    "YW9yZGluYXJ5IjogOCwgImV4dHJhX2ZhaWxlZCI6IDIsICJvbGl5IjogMSwgImJpcmluY2hpIjogMywgImlra2luY2hpIjogNSwg"
    "Im11dGF4YXNzaXMiOiAzLCAibm90X2ZpdCI6IDAsICJub19kZWdyZWVfbm90X2ZpdCI6IDAsICJleGN1c2VkX2Fic2VudCI6IDF9"
    "LCB7Im51bSI6IDEwLCAic2Nob29sIjogIjEwLW1ha3RhYiIsICJyYXdfbmFtZSI6ICIxMC3QvNCw0LrRgtCw0LEiLCAicGFydGlj"
    "aXBhbnRzIjogMzYsICJtYW5kYXRvcnkiOiA1LCAiZXh0cmFvcmRpbmFyeSI6IDMxLCAiZXh0cmFfZmFpbGVkIjogMTksICJvbGl5"
    "IjogMiwgImJpcmluY2hpIjogNiwgImlra2luY2hpIjogNywgIm11dGF4YXNzaXMiOiAxLCAibm90X2ZpdCI6IDEsICJub19kZWdy"
    "ZWVfbm90X2ZpdCI6IDAsICJleGN1c2VkX2Fic2VudCI6IDB9LCB7Im51bSI6IDExLCAic2Nob29sIjogIjExLW1ha3RhYiIsICJy"
    "YXdfbmFtZSI6ICIxMS3QvNCw0LrRgtCw0LEiLCAicGFydGljaXBhbnRzIjogMjksICJtYW5kYXRvcnkiOiAwLCAiZXh0cmFvcmRp"
    "bmFyeSI6IDI5LCAiZXh0cmFfZmFpbGVkIjogMTgsICJvbGl5IjogMiwgImJpcmluY2hpIjogMywgImlra2luY2hpIjogNCwgIm11"
    "dGF4YXNzaXMiOiAyLCAibm90X2ZpdCI6IDAsICJub19kZWdyZWVfbm90X2ZpdCI6IDAsICJleGN1c2VkX2Fic2VudCI6IDB9LCB7"
    "Im51bSI6IDEyLCAic2Nob29sIjogIjEyLW1ha3RhYiIsICJyYXdfbmFtZSI6ICIxMi3QvNCw0LrRgtCw0LEiLCAicGFydGljaXBh"
    "bnRzIjogMjAsICJtYW5kYXRvcnkiOiAzLCAiZXh0cmFvcmRpbmFyeSI6IDE3LCAiZXh0cmFfZmFpbGVkIjogMTQsICJvbGl5Ijog"
    "MiwgImJpcmluY2hpIjogMiwgImlra2luY2hpIjogMSwgIm11dGF4YXNzaXMiOiAxLCAibm90X2ZpdCI6IDAsICJub19kZWdyZWVf"
    "bm90X2ZpdCI6IDAsICJleGN1c2VkX2Fic2VudCI6IDB9LCB7Im51bSI6IDEzLCAic2Nob29sIjogIjEzLW1ha3RhYiIsICJyYXdf"
    "bmFtZSI6ICIxMy3QvNCw0LrRgtCw0LEiLCAicGFydGljaXBhbnRzIjogMjcsICJtYW5kYXRvcnkiOiA1LCAiZXh0cmFvcmRpbmFy"
    "eSI6IDIyLCAiZXh0cmFfZmFpbGVkIjogMTcsICJvbGl5IjogMSwgImJpcmluY2hpIjogMywgImlra2luY2hpIjogMiwgIm11dGF4"
    "YXNzaXMiOiAyLCAibm90X2ZpdCI6IDAsICJub19kZWdyZWVfbm90X2ZpdCI6IDIsICJleGN1c2VkX2Fic2VudCI6IDB9LCB7Im51"
    "bSI6IDE0LCAic2Nob29sIjogIjE0LW1ha3RhYiIsICJyYXdfbmFtZSI6ICIxNC3QvNCw0LrRgtCw0LEiLCAicGFydGljaXBhbnRz"
    "IjogMjEsICJtYW5kYXRvcnkiOiA2LCAiZXh0cmFvcmRpbmFyeSI6IDE1LCAiZXh0cmFfZmFpbGVkIjogOCwgIm9saXkiOiAxLCAi"
    "YmlyaW5jaGkiOiAyLCAiaWtraW5jaGkiOiAyLCAibXV0YXhhc3NpcyI6IDIsICJub3RfZml0IjogMSwgIm5vX2RlZ3JlZV9ub3Rf"
    "Zml0IjogMywgImV4Y3VzZWRfYWJzZW50IjogMH0sIHsibnVtIjogMTUsICJzY2hvb2wiOiAiMTUtbWFrdGFiIiwgInJhd19uYW1l"
    "IjogIjE1LdC80LDQutGC0LDQsSIsICJwYXJ0aWNpcGFudHMiOiAxOCwgIm1hbmRhdG9yeSI6IDEsICJleHRyYW9yZGluYXJ5Ijog"
    "MTcsICJleHRyYV9mYWlsZWQiOiA1LCAib2xpeSI6IDIsICJiaXJpbmNoaSI6IDQsICJpa2tpbmNoaSI6IDYsICJtdXRheGFzc2lz"
    "IjogMSwgIm5vdF9maXQiOiAwLCAibm9fZGVncmVlX25vdF9maXQiOiAwLCAiZXhjdXNlZF9hYnNlbnQiOiAwfSwgeyJudW0iOiAx"
    "NiwgInNjaG9vbCI6ICIxNi1tYWt0YWIiLCAicmF3X25hbWUiOiAiMTYt0LzQsNC60YLQsNCxIiwgInBhcnRpY2lwYW50cyI6IDks"
    "ICJtYW5kYXRvcnkiOiAxLCAiZXh0cmFvcmRpbmFyeSI6IDgsICJleHRyYV9mYWlsZWQiOiAzLCAib2xpeSI6IDMsICJiaXJpbmNo"
    "aSI6IDIsICJpa2tpbmNoaSI6IDAsICJtdXRheGFzc2lzIjogMSwgIm5vdF9maXQiOiAwLCAibm9fZGVncmVlX25vdF9maXQiOiAw"
    "LCAiZXhjdXNlZF9hYnNlbnQiOiAwfSwgeyJudW0iOiAxNywgInNjaG9vbCI6ICIxNy1tYWt0YWIiLCAicmF3X25hbWUiOiAiMTct"
    "0LzQsNC60YLQsNCxIiwgInBhcnRpY2lwYW50cyI6IDI5LCAibWFuZGF0b3J5IjogMywgImV4dHJhb3JkaW5hcnkiOiAyNiwgImV4"
    "dHJhX2ZhaWxlZCI6IDE0LCAib2xpeSI6IDEsICJiaXJpbmNoaSI6IDUsICJpa2tpbmNoaSI6IDgsICJtdXRheGFzc2lzIjogMSwg"
    "Im5vdF9maXQiOiAwLCAibm9fZGVncmVlX25vdF9maXQiOiAwLCAiZXhjdXNlZF9hYnNlbnQiOiAwfSwgeyJudW0iOiAxOCwgInNj"
    "aG9vbCI6ICIxOC1tYWt0YWIiLCAicmF3X25hbWUiOiAiMTgt0LzQsNC60YLQsNCxIiwgInBhcnRpY2lwYW50cyI6IDIwLCAibWFu"
    "ZGF0b3J5IjogMywgImV4dHJhb3JkaW5hcnkiOiAxNywgImV4dHJhX2ZhaWxlZCI6IDcsICJvbGl5IjogMCwgImJpcmluY2hpIjog"
    "NywgImlra2luY2hpIjogMywgIm11dGF4YXNzaXMiOiAzLCAibm90X2ZpdCI6IDAsICJub19kZWdyZWVfbm90X2ZpdCI6IDAsICJl"
    "eGN1c2VkX2Fic2VudCI6IDB9LCB7Im51bSI6IDE5LCAic2Nob29sIjogIjE5LW1ha3RhYiIsICJyYXdfbmFtZSI6ICIxOS3QvNCw"
    "0LrRgtCw0LEiLCAicGFydGljaXBhbnRzIjogMjAsICJtYW5kYXRvcnkiOiAyLCAiZXh0cmFvcmRpbmFyeSI6IDE4LCAiZXh0cmFf"
    "ZmFpbGVkIjogMTAsICJvbGl5IjogMiwgImJpcmluY2hpIjogMywgImlra2luY2hpIjogNCwgIm11dGF4YXNzaXMiOiAwLCAibm90"
    "X2ZpdCI6IDEsICJub19kZWdyZWVfbm90X2ZpdCI6IDAsICJleGN1c2VkX2Fic2VudCI6IDF9LCB7Im51bSI6IDIwLCAic2Nob29s"
    "IjogIjIwLW1ha3RhYiIsICJyYXdfbmFtZSI6ICIyMC3QvNCw0LrRgtCw0LEiLCAicGFydGljaXBhbnRzIjogMTIsICJtYW5kYXRv"
    "cnkiOiAyLCAiZXh0cmFvcmRpbmFyeSI6IDEwLCAiZXh0cmFfZmFpbGVkIjogNywgIm9saXkiOiAxLCAiYmlyaW5jaGkiOiAwLCAi"
    "aWtraW5jaGkiOiAzLCAibXV0YXhhc3NpcyI6IDAsICJub3RfZml0IjogMSwgIm5vX2RlZ3JlZV9ub3RfZml0IjogMCwgImV4Y3Vz"
    "ZWRfYWJzZW50IjogMH0sIHsibnVtIjogMjEsICJzY2hvb2wiOiAiMjEtbWFrdGFiIiwgInJhd19uYW1lIjogIjIxLdC80LDQutGC"
    "0LDQsSIsICJwYXJ0aWNpcGFudHMiOiAzNiwgIm1hbmRhdG9yeSI6IDQsICJleHRyYW9yZGluYXJ5IjogMzIsICJleHRyYV9mYWls"
    "ZWQiOiAyMSwgIm9saXkiOiA1LCAiYmlyaW5jaGkiOiA1LCAiaWtraW5jaGkiOiAzLCAibXV0YXhhc3NpcyI6IDIsICJub3RfZml0"
    "IjogMSwgIm5vX2RlZ3JlZV9ub3RfZml0IjogMCwgImV4Y3VzZWRfYWJzZW50IjogMX0sIHsibnVtIjogMjIsICJzY2hvb2wiOiAi"
    "MjItbWFrdGFiIiwgInJhd19uYW1lIjogIjIyLdC80LDQutGC0LDQsSIsICJwYXJ0aWNpcGFudHMiOiAyMCwgIm1hbmRhdG9yeSI6"
    "IDMsICJleHRyYW9yZGluYXJ5IjogMTcsICJleHRyYV9mYWlsZWQiOiA5LCAib2xpeSI6IDIsICJiaXJpbmNoaSI6IDMsICJpa2tp"
    "bmNoaSI6IDYsICJtdXRheGFzc2lzIjogMCwgIm5vdF9maXQiOiAwLCAibm9fZGVncmVlX25vdF9maXQiOiAwLCAiZXhjdXNlZF9h"
    "YnNlbnQiOiAxfSwgeyJudW0iOiAyMywgInNjaG9vbCI6ICIyMy1tYWt0YWIiLCAicmF3X25hbWUiOiAiMjMt0LzQsNC60YLQsNCx"
    "IiwgInBhcnRpY2lwYW50cyI6IDQsICJtYW5kYXRvcnkiOiAyLCAiZXh0cmFvcmRpbmFyeSI6IDIsICJleHRyYV9mYWlsZWQiOiAx"
    "LCAib2xpeSI6IDEsICJiaXJpbmNoaSI6IDEsICJpa2tpbmNoaSI6IDEsICJtdXRheGFzc2lzIjogMSwgIm5vdF9maXQiOiAwLCAi"
    "bm9fZGVncmVlX25vdF9maXQiOiAwLCAiZXhjdXNlZF9hYnNlbnQiOiAwfSwgeyJudW0iOiAyNCwgInNjaG9vbCI6ICIyNC1tYWt0"
    "YWIiLCAicmF3X25hbWUiOiAiMjQt0LzQsNC60YLQsNCxIiwgInBhcnRpY2lwYW50cyI6IDUsICJtYW5kYXRvcnkiOiAxLCAiZXh0"
    "cmFvcmRpbmFyeSI6IDQsICJleHRyYV9mYWlsZWQiOiAyLCAib2xpeSI6IDAsICJiaXJpbmNoaSI6IDEsICJpa2tpbmNoaSI6IDIs"
    "ICJtdXRheGFzc2lzIjogMCwgIm5vdF9maXQiOiAwLCAibm9fZGVncmVlX25vdF9maXQiOiAwLCAiZXhjdXNlZF9hYnNlbnQiOiAw"
    "fSwgeyJudW0iOiAyNSwgInNjaG9vbCI6ICIyNS1tYWt0YWIiLCAicmF3X25hbWUiOiAiMjUt0LzQsNC60YLQsNCxIiwgInBhcnRp"
    "Y2lwYW50cyI6IDEwLCAibWFuZGF0b3J5IjogMSwgImV4dHJhb3JkaW5hcnkiOiA5LCAiZXh0cmFfZmFpbGVkIjogMywgIm9saXki"
    "OiAxLCAiYmlyaW5jaGkiOiAzLCAiaWtraW5jaGkiOiAzLCAibXV0YXhhc3NpcyI6IDAsICJub3RfZml0IjogMCwgIm5vX2RlZ3Jl"
    "ZV9ub3RfZml0IjogMCwgImV4Y3VzZWRfYWJzZW50IjogMH0sIHsibnVtIjogMjYsICJzY2hvb2wiOiAiMjYtbWFrdGFiIiwgInJh"
    "d19uYW1lIjogIjI2LdC80LDQutGC0LDQsSIsICJwYXJ0aWNpcGFudHMiOiA2LCAibWFuZGF0b3J5IjogMSwgImV4dHJhb3JkaW5h"
    "cnkiOiA1LCAiZXh0cmFfZmFpbGVkIjogMywgIm9saXkiOiAwLCAiYmlyaW5jaGkiOiAxLCAiaWtraW5jaGkiOiAxLCAibXV0YXhh"
    "c3NpcyI6IDEsICJub3RfZml0IjogMCwgIm5vX2RlZ3JlZV9ub3RfZml0IjogMCwgImV4Y3VzZWRfYWJzZW50IjogMH0sIHsibnVt"
    "IjogMjcsICJzY2hvb2wiOiAiMjctbWFrdGFiIiwgInJhd19uYW1lIjogIjI3LdC80LDQutGC0LDQsSIsICJwYXJ0aWNpcGFudHMi"
    "OiAxNiwgIm1hbmRhdG9yeSI6IDAsICJleHRyYW9yZGluYXJ5IjogMTYsICJleHRyYV9mYWlsZWQiOiA4LCAib2xpeSI6IDIsICJi"
    "aXJpbmNoaSI6IDEsICJpa2tpbmNoaSI6IDMsICJtdXRheGFzc2lzIjogMiwgIm5vdF9maXQiOiAwLCAibm9fZGVncmVlX25vdF9m"
    "aXQiOiAwLCAiZXhjdXNlZF9hYnNlbnQiOiAxfSwgeyJudW0iOiAyOCwgInNjaG9vbCI6ICIyOC1tYWt0YWIiLCAicmF3X25hbWUi"
    "OiAiMjgt0LzQsNC60YLQsNCxIiwgInBhcnRpY2lwYW50cyI6IDI2LCAibWFuZGF0b3J5IjogMSwgImV4dHJhb3JkaW5hcnkiOiAy"
    "NSwgImV4dHJhX2ZhaWxlZCI6IDEzLCAib2xpeSI6IDIsICJiaXJpbmNoaSI6IDQsICJpa2tpbmNoaSI6IDYsICJtdXRheGFzc2lz"
    "IjogMSwgIm5vdF9maXQiOiAwLCAibm9fZGVncmVlX25vdF9maXQiOiAwLCAiZXhjdXNlZF9hYnNlbnQiOiAxfSwgeyJudW0iOiAy"
    "OSwgInNjaG9vbCI6ICIyOS1tYWt0YWIiLCAicmF3X25hbWUiOiAiMjkt0LzQsNC60YLQsNCxIiwgInBhcnRpY2lwYW50cyI6IDEw"
    "LCAibWFuZGF0b3J5IjogMSwgImV4dHJhb3JkaW5hcnkiOiA5LCAiZXh0cmFfZmFpbGVkIjogMywgIm9saXkiOiAyLCAiYmlyaW5j"
    "aGkiOiAzLCAiaWtraW5jaGkiOiAxLCAibXV0YXhhc3NpcyI6IDEsICJub3RfZml0IjogMCwgIm5vX2RlZ3JlZV9ub3RfZml0Ijog"
    "MCwgImV4Y3VzZWRfYWJzZW50IjogMH0sIHsibnVtIjogMzAsICJzY2hvb2wiOiAiMzAtbWFrdGFiIiwgInJhd19uYW1lIjogIjMw"
    "LW1ha3RhYiIsICJwYXJ0aWNpcGFudHMiOiAyOSwgIm1hbmRhdG9yeSI6IDEsICJleHRyYW9yZGluYXJ5IjogMjgsICJleHRyYV9m"
    "YWlsZWQiOiAxMSwgIm9saXkiOiAzLCAiYmlyaW5jaGkiOiA4LCAiaWtraW5jaGkiOiA2LCAibXV0YXhhc3NpcyI6IDEsICJub3Rf"
    "Zml0IjogMCwgIm5vX2RlZ3JlZV9ub3RfZml0IjogMCwgImV4Y3VzZWRfYWJzZW50IjogMX0sIHsibnVtIjogMzEsICJzY2hvb2wi"
    "OiAiMzEtbWFrdGFiIiwgInJhd19uYW1lIjogIjMxLdC80LDQutGC0LDQsSIsICJwYXJ0aWNpcGFudHMiOiAxNywgIm1hbmRhdG9y"
    "eSI6IDIsICJleHRyYW9yZGluYXJ5IjogMTUsICJleHRyYV9mYWlsZWQiOiA4LCAib2xpeSI6IDIsICJiaXJpbmNoaSI6IDQsICJp"
    "a2tpbmNoaSI6IDEsICJtdXRheGFzc2lzIjogMSwgIm5vdF9maXQiOiAxLCAibm9fZGVncmVlX25vdF9maXQiOiAwLCAiZXhjdXNl"
    "ZF9hYnNlbnQiOiAxfSwgeyJudW0iOiAzMiwgInNjaG9vbCI6ICIzMi1tYWt0YWIiLCAicmF3X25hbWUiOiAiMzIt0LzQsNC60YLQ"
    "sNCxIiwgInBhcnRpY2lwYW50cyI6IDE3LCAibWFuZGF0b3J5IjogMCwgImV4dHJhb3JkaW5hcnkiOiAxNywgImV4dHJhX2ZhaWxl"
    "ZCI6IDQsICJvbGl5IjogNSwgImJpcmluY2hpIjogMywgImlra2luY2hpIjogNSwgIm11dGF4YXNzaXMiOiAwLCAibm90X2ZpdCI6"
    "IDAsICJub19kZWdyZWVfbm90X2ZpdCI6IDAsICJleGN1c2VkX2Fic2VudCI6IDB9LCB7Im51bSI6IDMzLCAic2Nob29sIjogIjMz"
    "LW1ha3RhYiIsICJyYXdfbmFtZSI6ICIzMy0g0LzQsNC60YLQsNCxIiwgInBhcnRpY2lwYW50cyI6IDUxLCAibWFuZGF0b3J5Ijog"
    "MiwgImV4dHJhb3JkaW5hcnkiOiA0OSwgImV4dHJhX2ZhaWxlZCI6IDE3LCAib2xpeSI6IDUsICJiaXJpbmNoaSI6IDE5LCAiaWtr"
    "aW5jaGkiOiA4LCAibXV0YXhhc3NpcyI6IDIsICJub3RfZml0IjogMCwgIm5vX2RlZ3JlZV9ub3RfZml0IjogMCwgImV4Y3VzZWRf"
    "YWJzZW50IjogMH1dLCAiaGlnaF9zY29yZXJzIjogW3sibnVtIjogMSwgInJlZ2lvbiI6ICJOYXZvaXkgdmlsb3lhdGkiLCAiZGlz"
    "dHJpY3QiOiAiS2FybWFuYSB0dW1hbmkiLCAic2Nob29sIjogIjIxIC0gc29ubGkgdW11bXRh4oCYbGltIG1ha3RhYmkiLCAiYXBw"
    "X2lkIjogIkEtMTI4NDQ3NiIsICJmdWxsX25hbWUiOiAiTU9ITEFST1lJTSBCQUhST01PVkEgT1RBQkVLIFFJWkkiLCAic3ViamVj"
    "dCI6ICJCb3NobGFuZ+KAmGljaCB0YeKAmGxpbSIsICJzY29yZSI6IDg2LCAiY2F0ZWdvcnkiOiAiT2xpeSB0b2lmYSIsICJjZXJ0"
    "X3NlcmllcyI6ICJNTVRWLVBBLU8iLCAiY2VydF9udW1iZXIiOiAiMDA0NTA2MyIsICJ5ZWFyIjogMjAyNiwgInBlcmlvZCI6ICJZ"
    "YW52YXItaXl1biJ9LCB7Im51bSI6IDIsICJyZWdpb24iOiAiTmF2b2l5IHZpbG95YXRpIiwgImRpc3RyaWN0IjogIkthcm1hbmEg"
    "dHVtYW5pIiwgInNjaG9vbCI6ICIzMi1zb25saSB1bXVtaXkgbydydGEgdGEnbGltIG1ha3RhYmkiLCAiYXBwX2lkIjogIkEtMTI4"
    "MzAxMiIsICJmdWxsX25hbWUiOiAiVU1JREEgR+KAmEFZQlVMTE9ZRVZBIEFITUFUT1ZOQSIsICJzdWJqZWN0IjogIk9uYSB0aWxp"
    "IHZhIGFkYWJpeW90IChvyrt6YmVrIHNpbmZsYXIgdWNodW4pIiwgInNjb3JlIjogODgsICJjYXRlZ29yeSI6ICJPbGl5IHRvaWZh"
    "IiwgImNlcnRfc2VyaWVzIjogIk1NVFYtUEEtTyIsICJjZXJ0X251bWJlciI6ICIwMDQ0OTExIiwgInllYXIiOiAyMDI2LCAicGVy"
    "aW9kIjogIllhbnZhci1peXVuIn0sIHsibnVtIjogMywgInJlZ2lvbiI6ICJOYXZvaXkgdmlsb3lhdGkiLCAiZGlzdHJpY3QiOiAi"
    "S2FybWFuYSB0dW1hbmkiLCAic2Nob29sIjogIjMyIC0gc29ubGkgdW11bXRh4oCYbGltIG1ha3RhYmkiLCAiYXBwX2lkIjogIkEt"
    "MTI4MTQ2MyIsICJmdWxsX25hbWUiOiAiSVJPREEgRkFYUklZRVZBIEZBU0xJRERJTiBRSVpJIiwgInN1YmplY3QiOiAiT25hIHRp"
    "bGkgdmEgYWRhYml5b3QgKG/Ku3piZWsgc2luZmxhciB1Y2h1bikiLCAic2NvcmUiOiA5NiwgImNhdGVnb3J5IjogIk9saXkgdG9p"
    "ZmEiLCAiY2VydF9zZXJpZXMiOiAiTU1UVi1QQS1PIiwgImNlcnRfbnVtYmVyIjogIjAwNDQ3NzAiLCAieWVhciI6IDIwMjYsICJw"
    "ZXJpb2QiOiAiWWFudmFyLWl5dW4ifSwgeyJudW0iOiA0LCAicmVnaW9uIjogIk5hdm9peSB2aWxveWF0aSIsICJkaXN0cmljdCI6"
    "ICJLYXJtYW5hIHR1bWFuaSIsICJzY2hvb2wiOiAiMzAgLSBzb25saSB1bXVtdGHigJhsaW0gbWFrdGFiaSIsICJhcHBfaWQiOiAi"
    "QS0xMjk0MTUxIiwgImZ1bGxfbmFtZSI6ICJMT0JBUiBNQU1BUkFYSU1PVkEgSkFNT0xJRERJTk9WTkEiLCAic3ViamVjdCI6ICJK"
    "aXNtb25peSB0YXJiaXlhIChVbXVtdGEnbGltKSIsICJzY29yZSI6IDg4LCAiY2F0ZWdvcnkiOiAiT2xpeSB0b2lmYSIsICJjZXJ0"
    "X3NlcmllcyI6ICJNTVRWLVBBLU8iLCAiY2VydF9udW1iZXIiOiAiMDA0NTk1MyIsICJ5ZWFyIjogMjAyNiwgInBlcmlvZCI6ICJZ"
    "YW52YXItaXl1biJ9LCB7Im51bSI6IDUsICJyZWdpb24iOiAiTmF2b2l5IHZpbG95YXRpIiwgImRpc3RyaWN0IjogIkthcm1hbmEg"
    "dHVtYW5pIiwgInNjaG9vbCI6ICI3IC0gc29ubGkgdW11bXRh4oCYbGltIG1ha3RhYmkiLCAiYXBwX2lkIjogIkEtMTI5NjU3NyIs"
    "ICJmdWxsX25hbWUiOiAiSkFNU0hJRCBJWlpBVFVMTEFZRVYgU0hVWFJBVCBP4oCYR+KAmExJIiwgInN1YmplY3QiOiAiTWF0ZW1h"
    "dGlrYSIsICJzY29yZSI6IDkyLCAiY2F0ZWdvcnkiOiAiT2xpeSB0b2lmYSIsICJjZXJ0X3NlcmllcyI6ICJNTVRWLVBBLU8iLCAi"
    "Y2VydF9udW1iZXIiOiAiMDA0NjE1NCIsICJ5ZWFyIjogMjAyNiwgInBlcmlvZCI6ICJZYW52YXItaXl1biJ9LCB7Im51bSI6IDYs"
    "ICJyZWdpb24iOiAiTmF2b2l5IHZpbG95YXRpIiwgImRpc3RyaWN0IjogIkthcm1hbmEgdHVtYW5pIiwgInNjaG9vbCI6ICIyMyAt"
    "IHNvbmxpIHVtdW10YeKAmGxpbSBtYWt0YWJpIiwgImFwcF9pZCI6ICJBLTEyOTg1NzgiLCAiZnVsbF9uYW1lIjogIk5JTFVGQVIg"
    "SUJSQUdJTU9WQSBMQVRJRiBRSVpJIiwgInN1YmplY3QiOiAiQm9zaGxhbmfigJhpY2ggdGHigJhsaW0iLCAic2NvcmUiOiA4Niwg"
    "ImNhdGVnb3J5IjogIk9saXkgdG9pZmEiLCAiY2VydF9zZXJpZXMiOiAiTU1UVi1QQS1PIiwgImNlcnRfbnVtYmVyIjogIjAwNDYz"
    "MzIiLCAieWVhciI6IDIwMjYsICJwZXJpb2QiOiAiWWFudmFyLWl5dW4ifSwgeyJudW0iOiA3LCAicmVnaW9uIjogIk5hdm9peSB2"
    "aWxveWF0aSIsICJkaXN0cmljdCI6ICJLYXJtYW5hIHR1bWFuaSIsICJzY2hvb2wiOiAiMzMtc29ubGkgdW11bXRh4oCYbGltIG1h"
    "a3RhYmkiLCAiYXBwX2lkIjogIkEtMTMwMDAxMyIsICJmdWxsX25hbWUiOiAiTVVOSVNBIFFVRFJBVE9WQSBCT1pPUiBRSVpJIiwg"
    "InN1YmplY3QiOiAiSmlzbW9uaXkgdGFyYml5YSAoVW11bXRhJ2xpbSkiLCAic2NvcmUiOiA4OCwgImNhdGVnb3J5IjogIkJpcmlu"
    "Y2hpIHRvaWZhIiwgImNlcnRfc2VyaWVzIjogIk1NVFYtUEEtSSIsICJjZXJ0X251bWJlciI6ICIwMjI2NTc3IiwgInllYXIiOiAy"
    "MDI2LCAicGVyaW9kIjogIllhbnZhci1peXVuIn0sIHsibnVtIjogOCwgInJlZ2lvbiI6ICJOYXZvaXkgdmlsb3lhdGkiLCAiZGlz"
    "dHJpY3QiOiAiS2FybWFuYSB0dW1hbmkiLCAic2Nob29sIjogIjMzLXNvbmxpIHVtdW10YeKAmGxpbSBtYWt0YWJpIiwgImFwcF9p"
    "ZCI6ICJBLTEzMjAyOTciLCAiZnVsbF9uYW1lIjogIkZBUklEQSBKQVNVUk9WQSBBTlZBUkpPTiBRSVpJIiwgInN1YmplY3QiOiAi"
    "Qm9zaGxhbmfigJhpY2ggdGHigJhsaW0iLCAic2NvcmUiOiA4OCwgImNhdGVnb3J5IjogIkJpcmluY2hpIHRvaWZhIiwgImNlcnRf"
    "c2VyaWVzIjogIk1NVFYtUEEtSSIsICJjZXJ0X251bWJlciI6ICIwMjI4OTA1IiwgInllYXIiOiAyMDI2LCAicGVyaW9kIjogIllh"
    "bnZhci1peXVuIn0sIHsibnVtIjogOSwgInJlZ2lvbiI6ICJOYXZvaXkgdmlsb3lhdGkiLCAiZGlzdHJpY3QiOiAiS2FybWFuYSB0"
    "dW1hbmkiLCAic2Nob29sIjogIjI3IC0gc29ubGkgdW11bXRh4oCYbGltIG1ha3RhYmkiLCAiYXBwX2lkIjogIkEtMTMwMTAzNSIs"
    "ICJmdWxsX25hbWUiOiAiR1VMTk9aQSBPVEFRVUxPVkEgQlVSWE9OT1ZOQSIsICJzdWJqZWN0IjogIlRhcmJpeWEiLCAic2NvcmUi"
    "OiA5NCwgImNhdGVnb3J5IjogIk9saXkgdG9pZmEiLCAiY2VydF9zZXJpZXMiOiAiTU1UVi1QQS1PIiwgImNlcnRfbnVtYmVyIjog"
    "IjAwNDY1NDgiLCAieWVhciI6IDIwMjYsICJwZXJpb2QiOiAiWWFudmFyLWl5dW4ifSwgeyJudW0iOiAxMCwgInJlZ2lvbiI6ICJO"
    "YXZvaXkgdmlsb3lhdGkiLCAiZGlzdHJpY3QiOiAiS2FybWFuYSB0dW1hbmkiLCAic2Nob29sIjogIjQgLSBzb25saSBJRFVNIiwg"
    "ImFwcF9pZCI6ICJBLTEzMjA2ODEiLCAiZnVsbF9uYW1lIjogIkRJTE5PWkEgQURJWk9WQSBNT1hJRElMT1ZOQSIsICJzdWJqZWN0"
    "IjogIk1hdGVtYXRpa2EiLCAic2NvcmUiOiA4OCwgImNhdGVnb3J5IjogIk9saXkgdG9pZmEiLCAiY2VydF9zZXJpZXMiOiAiTU1U"
    "Vi1QQS1PIiwgImNlcnRfbnVtYmVyIjogIjAwNDc4ODgiLCAieWVhciI6IDIwMjYsICJwZXJpb2QiOiAiWWFudmFyLWl5dW4ifSwg"
    "eyJudW0iOiAxMSwgInJlZ2lvbiI6ICJOYXZvaXkgdmlsb3lhdGkiLCAiZGlzdHJpY3QiOiAiS2FybWFuYSB0dW1hbmkiLCAic2No"
    "b29sIjogIkthcm1hbmEgdHVtYW5pIDItc29uIEJNU00iLCAiYXBwX2lkIjogIkEtMTMyMDg4OCIsICJmdWxsX25hbWUiOiAiWU9S"
    "UUlOT1kgQVhBVE9WQSBBWFJBUk9WTkEiLCAic3ViamVjdCI6ICJUYXN2aXJpeSBzYW7igJhhdCIsICJzY29yZSI6IDkwLCAiY2F0"
    "ZWdvcnkiOiAiT2xpeSB0b2lmYSIsICJjZXJ0X3NlcmllcyI6ICJNTVRWLVBBLU8iLCAiY2VydF9udW1iZXIiOiAiMDA0NzkwNCIs"
    "ICJ5ZWFyIjogMjAyNiwgInBlcmlvZCI6ICJZYW52YXItaXl1biJ9LCB7Im51bSI6IDEyLCAicmVnaW9uIjogIk5hdm9peSB2aWxv"
    "eWF0aSIsICJkaXN0cmljdCI6ICJLYXJtYW5hIHR1bWFuaSIsICJzY2hvb2wiOiAiMTYtbWFrdGFiZ2FjaGEgdGEnbGltIHRhc2hr"
    "aWxvdGkiLCAiYXBwX2lkIjogIkEtMTMxMjUwNSIsICJmdWxsX25hbWUiOiAiTklMVUZBUiBPUklQT1ZBIFBBUkRBWUVWTkEiLCAi"
    "c3ViamVjdCI6ICJP4oCYcWl0dXZjaGktbG9nb3BlZCAoTWFrdGFiZ2FjaGEpIiwgInNjb3JlIjogODYsICJjYXRlZ29yeSI6ICJP"
    "bGl5IHRvaWZhIiwgImNlcnRfc2VyaWVzIjogIk1NVFYtUEEtTyIsICJjZXJ0X251bWJlciI6ICIwMDQ3MzYyIiwgInllYXIiOiAy"
    "MDI2LCAicGVyaW9kIjogIllhbnZhci1peXVuIn0sIHsibnVtIjogMTMsICJyZWdpb24iOiAiTmF2b2l5IHZpbG95YXRpIiwgImRp"
    "c3RyaWN0IjogIkthcm1hbmEgdHVtYW5pIiwgInNjaG9vbCI6ICIxMCAtIHNvbmxpIHVtdW10YeKAmGxpbSBtYWt0YWJpIiwgImFw"
    "cF9pZCI6ICJBLTEzMTA5MTQiLCAiZnVsbF9uYW1lIjogIlNIQVhMTyBLT01JTE9WQSBTSEVSWk9EIFFJWkkiLCAic3ViamVjdCI6"
    "ICJPbmEgdGlsaSB2YSBhZGFiaXlvdCAob8q7emJlayBzaW5mbGFyIHVjaHVuKSIsICJzY29yZSI6IDg4LCAiY2F0ZWdvcnkiOiAi"
    "T2xpeSB0b2lmYSIsICJjZXJ0X3NlcmllcyI6ICJNTVRWLVBBLU8iLCAiY2VydF9udW1iZXIiOiAiMDA0NzI3MSIsICJ5ZWFyIjog"
    "MjAyNiwgInBlcmlvZCI6ICJZYW52YXItaXl1biJ9LCB7Im51bSI6IDE0LCAicmVnaW9uIjogIk5hdm9peSB2aWxveWF0aSIsICJk"
    "aXN0cmljdCI6ICJLYXJtYW5hIHR1bWFuaSIsICJzY2hvb2wiOiAiMzItc29ubGkgdW11bWl5IG8ncnRhIHRhJ2xpbSBtYWt0YWJp"
    "IiwgImFwcF9pZCI6ICJBLTEzMzgzNjQiLCAiZnVsbF9uYW1lIjogIkRJTFNPUkEgQk9CT1FVTE9WQSBCT0JPTVVST0QgUUlaSSIs"
    "ICJzdWJqZWN0IjogIk9uYSB0aWxpIHZhIGFkYWJpeW90IChvyrt6YmVrIHNpbmZsYXIgdWNodW4pIiwgInNjb3JlIjogODYsICJj"
    "YXRlZ29yeSI6ICJPbGl5IHRvaWZhIiwgImNlcnRfc2VyaWVzIjogIk1NVFYtUEEtTyIsICJjZXJ0X251bWJlciI6ICIwMDQ5MDQz"
    "IiwgInllYXIiOiAyMDI2LCAicGVyaW9kIjogIllhbnZhci1peXVuIn0sIHsibnVtIjogMTUsICJyZWdpb24iOiAiTmF2b2l5IHZp"
    "bG95YXRpIiwgImRpc3RyaWN0IjogIkthcm1hbmEgdHVtYW5pIiwgInNjaG9vbCI6ICI0IC0gc29ubGkgSURVTSIsICJhcHBfaWQi"
    "OiAiQS0xMzYxMjc4IiwgImZ1bGxfbmFtZSI6ICJESUxOT1pBIE1BSklUT1ZBIEJBWFJJRERJTiBRSVpJIiwgInN1YmplY3QiOiAi"
    "T25hIHRpbGkgdmEgYWRhYml5b3QgKG/Ku3piZWsgc2luZmxhciB1Y2h1bikiLCAic2NvcmUiOiA5MCwgImNhdGVnb3J5IjogIk9s"
    "aXkgdG9pZmEiLCAiY2VydF9zZXJpZXMiOiAiTU1UVi1QQS1PIiwgImNlcnRfbnVtYmVyIjogIjAwNTA0NTQiLCAieWVhciI6IDIw"
    "MjYsICJwZXJpb2QiOiAiWWFudmFyLWl5dW4ifSwgeyJudW0iOiAxNiwgInJlZ2lvbiI6ICJOYXZvaXkgdmlsb3lhdGkiLCAiZGlz"
    "dHJpY3QiOiAiS2FybWFuYSB0dW1hbmkiLCAic2Nob29sIjogIjMgLSBzb25saSB1bXVtdGHigJhsaW0gbWFrdGFiaSIsICJhcHBf"
    "aWQiOiAiQS0xMzY1NjU5IiwgImZ1bGxfbmFtZSI6ICJJUk9EQSBVTUFST1ZBIFRVTEtJTk9WTkEiLCAic3ViamVjdCI6ICJPbmEg"
    "dGlsaSB2YSBhZGFiaXlvdCAob8q7emJlayBzaW5mbGFyIHVjaHVuKSIsICJzY29yZSI6IDg4LCAiY2F0ZWdvcnkiOiAiT2xpeSB0"
    "b2lmYSIsICJjZXJ0X3NlcmllcyI6ICJNTVRWLVBBLU8iLCAiY2VydF9udW1iZXIiOiAiMDA1MDc1MSIsICJ5ZWFyIjogMjAyNiwg"
    "InBlcmlvZCI6ICJZYW52YXItaXl1biJ9LCB7Im51bSI6IDE3LCAicmVnaW9uIjogIk5hdm9peSB2aWxveWF0aSIsICJkaXN0cmlj"
    "dCI6ICJLYXJtYW5hIHR1bWFuaSIsICJzY2hvb2wiOiAiNiAtIHNvbmxpIHVtdW10YeKAmGxpbSBtYWt0YWJpIiwgImFwcF9pZCI6"
    "ICJBLTEzMTg3NDMiLCAiZnVsbF9uYW1lIjogIlNJVE9SQSBKT+KAmFJBWUVWQSBCQVhUSUxMTyBRSVpJIiwgInN1YmplY3QiOiAi"
    "SmlzbW9uaXkgdGFyYml5YSAoVW11bXRhJ2xpbSkiLCAic2NvcmUiOiA4NywgImNhdGVnb3J5IjogIk9saXkgdG9pZmEiLCAiY2Vy"
    "dF9zZXJpZXMiOiAiTU1UVi1QQS1PIiwgImNlcnRfbnVtYmVyIjogIjAwNDc3NjAiLCAieWVhciI6IDIwMjYsICJwZXJpb2QiOiAi"
    "WWFudmFyLWl5dW4ifSwgeyJudW0iOiAxOCwgInJlZ2lvbiI6ICJOYXZvaXkgdmlsb3lhdGkiLCAiZGlzdHJpY3QiOiAiS2FybWFu"
    "YSB0dW1hbmkiLCAic2Nob29sIjogIjIgLSBzb25saSBJRFVNIiwgImFwcF9pZCI6ICJBLTEzNDcxOTQiLCAiZnVsbF9uYW1lIjog"
    "IklST0RBIElEUklTT1ZBIE9CSVRPVk5BIiwgInN1YmplY3QiOiAiVGFyYml5YSIsICJzY29yZSI6IDg2LCAiY2F0ZWdvcnkiOiAi"
    "T2xpeSB0b2lmYSIsICJjZXJ0X3NlcmllcyI6ICJNTVRWLVBBLU8iLCAiY2VydF9udW1iZXIiOiAiMDA0OTYxMiIsICJ5ZWFyIjog"
    "MjAyNiwgInBlcmlvZCI6ICJZYW52YXItaXl1biJ9LCB7Im51bSI6IDE5LCAicmVnaW9uIjogIk5hdm9peSB2aWxveWF0aSIsICJk"
    "aXN0cmljdCI6ICJLYXJtYW5hIHR1bWFuaSIsICJzY2hvb2wiOiAiMSAtIHNvbmxpIHVtdW10YeKAmGxpbSBtYWt0YWJpIiwgImFw"
    "cF9pZCI6ICJBLTEzNTc3OTEiLCAiZnVsbF9uYW1lIjogIkZJUlVaQSBBRElaT1ZBIEFESVpPVk5BIiwgInN1YmplY3QiOiAiVGFy"
    "Yml5YSIsICJzY29yZSI6IDkyLCAiY2F0ZWdvcnkiOiAiT2xpeSB0b2lmYSIsICJjZXJ0X3NlcmllcyI6ICJNTVRWLVBBLU8iLCAi"
    "Y2VydF9udW1iZXIiOiAiMDA1MDIwNCIsICJ5ZWFyIjogMjAyNiwgInBlcmlvZCI6ICJZYW52YXItaXl1biJ9LCB7Im51bSI6IDIw"
    "LCAicmVnaW9uIjogIk5hdm9peSB2aWxveWF0aSIsICJkaXN0cmljdCI6ICJLYXJtYW5hIHR1bWFuaSIsICJzY2hvb2wiOiAiMTcg"
    "LSBzb25saSB1bXVtdGHigJhsaW0gbWFrdGFiaSIsICJhcHBfaWQiOiAiQS0xMzQ4NzA0IiwgImZ1bGxfbmFtZSI6ICJTSEFYWk9E"
    "IFpPS0lST1YgQUxJU0hFUiBP4oCYR+KAmExJIiwgInN1YmplY3QiOiAiUnVzIHRpbGkgKG1pbGxpeSBtYWt0YWJsYXJkYSkiLCAi"
    "c2NvcmUiOiA5MiwgImNhdGVnb3J5IjogIkJpcmluY2hpIHRvaWZhIiwgImNlcnRfc2VyaWVzIjogIk1NVFYtUEEtSSIsICJjZXJ0"
    "X251bWJlciI6ICIwMjMxOTMzIiwgInllYXIiOiAyMDI2LCAicGVyaW9kIjogIllhbnZhci1peXVuIn0sIHsibnVtIjogMjEsICJy"
    "ZWdpb24iOiAiTmF2b2l5IHZpbG95YXRpIiwgImRpc3RyaWN0IjogIkthcm1hbmEgdHVtYW5pIiwgInNjaG9vbCI6ICIyMiAtIHNv"
    "bmxpIHVtdW10YeKAmGxpbSBtYWt0YWJpIiwgImFwcF9pZCI6ICJBLTEzNDk2MDUiLCAiZnVsbF9uYW1lIjogIkdP4oCYWkFMIFJB"
    "SE1BVFVMTE9ZRVZBIE9aT0QgUUlaSSIsICJzdWJqZWN0IjogIk11c2lxYSBtYWRhbml5YXRpIiwgInNjb3JlIjogODYsICJjYXRl"
    "Z29yeSI6ICJPbGl5IHRvaWZhIiwgImNlcnRfc2VyaWVzIjogIk1NVFYtUEEtTyIsICJjZXJ0X251bWJlciI6ICIwMDQ5NzM1Iiwg"
    "InllYXIiOiAyMDI2LCAicGVyaW9kIjogIllhbnZhci1peXVuIn0sIHsibnVtIjogMjIsICJyZWdpb24iOiAiTmF2b2l5IHZpbG95"
    "YXRpIiwgImRpc3RyaWN0IjogIkthcm1hbmEgdHVtYW5pIiwgInNjaG9vbCI6ICIzMSAtIHNvbmxpIHVtdW10YeKAmGxpbSBtYWt0"
    "YWJpIiwgImFwcF9pZCI6ICJBLTEzNzQxNTYiLCAiZnVsbF9uYW1lIjogIlJBTUFaT04gQUJEVVJBWE1PTk9WIElTUk9JTCBP4oCY"
    "R+KAmExJIiwgInN1YmplY3QiOiAiSmlzbW9uaXkgdGFyYml5YSAoVW11bXRhJ2xpbSkiLCAic2NvcmUiOiA4NiwgImNhdGVnb3J5"
    "IjogIk9saXkgdG9pZmEiLCAiY2VydF9zZXJpZXMiOiAiTU1UVi1QQS1PIiwgImNlcnRfbnVtYmVyIjogIjAwNTEzNjQiLCAieWVh"
    "ciI6IDIwMjYsICJwZXJpb2QiOiAiWWFudmFyLWl5dW4ifSwgeyJudW0iOiAyMywgInJlZ2lvbiI6ICJOYXZvaXkgdmlsb3lhdGki"
    "LCAiZGlzdHJpY3QiOiAiS2FybWFuYSB0dW1hbmkiLCAic2Nob29sIjogIjIxIC0gc29ubGkgdW11bXRh4oCYbGltIG1ha3RhYmki"
    "LCAiYXBwX2lkIjogIkEtMTM2ODQwOSIsICJmdWxsX25hbWUiOiAiRkFSWE9EIFJBWE1PTk9WIFNBRFJJVERJTk9WSUNIIiwgInN1"
    "YmplY3QiOiAiVGFyaXgiLCAic2NvcmUiOiA5MiwgImNhdGVnb3J5IjogIk9saXkgdG9pZmEiLCAiY2VydF9zZXJpZXMiOiAiTU1U"
    "Vi1QQS1PIiwgImNlcnRfbnVtYmVyIjogIjAwNTA5NTUiLCAieWVhciI6IDIwMjYsICJwZXJpb2QiOiAiWWFudmFyLWl5dW4ifSwg"
    "eyJudW0iOiAyNCwgInJlZ2lvbiI6ICJOYXZvaXkgdmlsb3lhdGkiLCAiZGlzdHJpY3QiOiAiS2FybWFuYSB0dW1hbmkiLCAic2No"
    "b29sIjogIjE1IC0gc29ubGkgdW11bXRh4oCYbGltIG1ha3RhYmkiLCAiYXBwX2lkIjogIkEtMTQyNzY5MiIsICJmdWxsX25hbWUi"
    "OiAiSVJPREEgSEFaUkFUT1ZBIEFTQVRJTExPIFFJWkkiLCAic3ViamVjdCI6ICJPbmEgdGlsaSB2YSBhZGFiaXlvdCAob8q7emJl"
    "ayBzaW5mbGFyIHVjaHVuKSIsICJzY29yZSI6IDk0LCAiY2F0ZWdvcnkiOiAiQmlyaW5jaGkgdG9pZmEiLCAiY2VydF9zZXJpZXMi"
    "OiAiTU1UVi1QQS1JIiwgImNlcnRfbnVtYmVyIjogIjAyNDA1MDMiLCAieWVhciI6IDIwMjYsICJwZXJpb2QiOiAiWWFudmFyLWl5"
    "dW4ifSwgeyJudW0iOiAyNSwgInJlZ2lvbiI6ICJOYXZvaXkgdmlsb3lhdGkiLCAiZGlzdHJpY3QiOiAiS2FybWFuYSB0dW1hbmki"
    "LCAic2Nob29sIjogIjEzIC0gc29ubGkgdW11bXRh4oCYbGltIG1ha3RhYmkiLCAiYXBwX2lkIjogIkEtMTM4MTMzOSIsICJmdWxs"
    "X25hbWUiOiAiRUxET1IgU0FGQVJPViBBU1JPUiBP4oCYR+KAmExJIiwgInN1YmplY3QiOiAiRml6aWthIiwgInNjb3JlIjogOTYs"
    "ICJjYXRlZ29yeSI6ICJPbGl5IHRvaWZhIiwgImNlcnRfc2VyaWVzIjogIk1NVFYtUEEtTyIsICJjZXJ0X251bWJlciI6ICIwMDUx"
    "ODcyIiwgInllYXIiOiAyMDI2LCAicGVyaW9kIjogIllhbnZhci1peXVuIn0sIHsibnVtIjogMjYsICJyZWdpb24iOiAiTmF2b2l5"
    "IHZpbG95YXRpIiwgImRpc3RyaWN0IjogIkthcm1hbmEgdHVtYW5pIiwgInNjaG9vbCI6ICIzMSAtIHNvbmxpIHVtdW10YeKAmGxp"
    "bSBtYWt0YWJpIiwgImFwcF9pZCI6ICJBLTEzODgyODMiLCAiZnVsbF9uYW1lIjogIlpBUk5JR09SIEJBWFJJRERJTk9WQSBCQVhT"
    "SFVMTE8gUUlaSSIsICJzdWJqZWN0IjogIkppc21vbml5IHRhcmJpeWEgKFVtdW10YSdsaW0pIiwgInNjb3JlIjogODYsICJjYXRl"
    "Z29yeSI6ICJCaXJpbmNoaSB0b2lmYSIsICJjZXJ0X3NlcmllcyI6ICJNTVRWLVBBLUkiLCAiY2VydF9udW1iZXIiOiAiMDIzNjI1"
    "NyIsICJ5ZWFyIjogMjAyNiwgInBlcmlvZCI6ICJZYW52YXItaXl1biJ9LCB7Im51bSI6IDI3LCAicmVnaW9uIjogIk5hdm9peSB2"
    "aWxveWF0aSIsICJkaXN0cmljdCI6ICJLYXJtYW5hIHR1bWFuaSIsICJzY2hvb2wiOiAiMTYgLSBzb25saSB1bXVtdGHigJhsaW0g"
    "bWFrdGFiaSIsICJhcHBfaWQiOiAiQS0xMzk5Mjc4IiwgImZ1bGxfbmFtZSI6ICJNQVJH4oCYVUJBIFJBSkFCT1ZBIEZBUlhPRE9W"
    "TkEiLCAic3ViamVjdCI6ICJNdXNpcWEgbWFkYW5peWF0aSIsICJzY29yZSI6IDkwLCAiY2F0ZWdvcnkiOiAiT2xpeSB0b2lmYSIs"
    "ICJjZXJ0X3NlcmllcyI6ICJNTVRWLVBBLU8iLCAiY2VydF9udW1iZXIiOiAiMDA1Mjk5MiIsICJ5ZWFyIjogMjAyNiwgInBlcmlv"
    "ZCI6ICJZYW52YXItaXl1biJ9LCB7Im51bSI6IDI4LCAicmVnaW9uIjogIk5hdm9peSB2aWxveWF0aSIsICJkaXN0cmljdCI6ICJL"
    "YXJtYW5hIHR1bWFuaSIsICJzY2hvb2wiOiAiOCAtIHNvbmxpIHVtdW10YeKAmGxpbSBtYWt0YWJpIiwgImFwcF9pZCI6ICJBLTE0"
    "MTExNzMiLCAiZnVsbF9uYW1lIjogIlVMVUfigJhCRUsgUElSTUFUT1YgTVVST0RJTE9ZRVZJQ0giLCAic3ViamVjdCI6ICJNdXNp"
    "cWEgbWFkYW5peWF0aSIsICJzY29yZSI6IDg2LCAiY2F0ZWdvcnkiOiAiT2xpeSB0b2lmYSIsICJjZXJ0X3NlcmllcyI6ICJNTVRW"
    "LVBBLU8iLCAiY2VydF9udW1iZXIiOiAiMDA1MzY2NCIsICJ5ZWFyIjogMjAyNiwgInBlcmlvZCI6ICJZYW52YXItaXl1biJ9LCB7"
    "Im51bSI6IDI5LCAicmVnaW9uIjogIk5hdm9peSB2aWxveWF0aSIsICJkaXN0cmljdCI6ICJLYXJtYW5hIHR1bWFuaSIsICJzY2hv"
    "b2wiOiAiMzMtc29ubGkgdW11bXRh4oCYbGltIG1ha3RhYmkiLCAiYXBwX2lkIjogIkEtMTQxNjcyOCIsICJmdWxsX25hbWUiOiAi"
    "U0FSVklOT1ogU09MSVlFVkEgU1VMVE9OIFFJWkkiLCAic3ViamVjdCI6ICJPbmEgdGlsaSB2YSBhZGFiaXlvdCAob8q7emJlayBz"
    "aW5mbGFyIHVjaHVuKSIsICJzY29yZSI6IDg2LCAiY2F0ZWdvcnkiOiAiT2xpeSB0b2lmYSIsICJjZXJ0X3NlcmllcyI6ICJNTVRW"
    "LVBBLU8iLCAiY2VydF9udW1iZXIiOiAiMDA1MzkzNCIsICJ5ZWFyIjogMjAyNiwgInBlcmlvZCI6ICJZYW52YXItaXl1biJ9LCB7"
    "Im51bSI6IDMwLCAicmVnaW9uIjogIk5hdm9peSB2aWxveWF0aSIsICJkaXN0cmljdCI6ICJLYXJtYW5hIHR1bWFuaSIsICJzY2hv"
    "b2wiOiAiNyAtIHNvbmxpIHVtdW10YeKAmGxpbSBtYWt0YWJpIiwgImFwcF9pZCI6ICJBLTE0NzIzMjgiLCAiZnVsbF9uYW1lIjog"
    "Ik5BUkdJWkEgQkFYUk9OT1ZBIEJBWFRJWU9ST1ZOQSIsICJzdWJqZWN0IjogIkJvc2hsYW5n4oCYaWNoIHRh4oCYbGltIiwgInNj"
    "b3JlIjogODYsICJjYXRlZ29yeSI6ICJPbGl5IHRvaWZhIiwgImNlcnRfc2VyaWVzIjogIk1NVFYtUEEtTyIsICJjZXJ0X251bWJl"
    "ciI6ICIwMDU3MzU2IiwgInllYXIiOiAyMDI2LCAicGVyaW9kIjogIllhbnZhci1peXVuIn0sIHsibnVtIjogMzEsICJyZWdpb24i"
    "OiAiTmF2b2l5IHZpbG95YXRpIiwgImRpc3RyaWN0IjogIkthcm1hbmEgdHVtYW5pIiwgInNjaG9vbCI6ICIxNSAtIHNvbmxpIHVt"
    "dW10YeKAmGxpbSBtYWt0YWJpIiwgImFwcF9pZCI6ICJBLTE0Nzk4NjgiLCAiZnVsbF9uYW1lIjogIkdVTEhBWU8gWE9MRE9SQUxJ"
    "WUVWQSBSQVZTSEFOIFFJWkkiLCAic3ViamVjdCI6ICJNdXNpcWEgbWFkYW5peWF0aSIsICJzY29yZSI6IDg5LCAiY2F0ZWdvcnki"
    "OiAiT2xpeSB0b2lmYSIsICJjZXJ0X3NlcmllcyI6ICJNTVRWLVBBLU8iLCAiY2VydF9udW1iZXIiOiAiMDA1Nzg1MyIsICJ5ZWFy"
    "IjogMjAyNiwgInBlcmlvZCI6ICJZYW52YXItaXl1biJ9LCB7Im51bSI6IDMyLCAicmVnaW9uIjogIk5hdm9peSB2aWxveWF0aSIs"
    "ICJkaXN0cmljdCI6ICJLYXJtYW5hIHR1bWFuaSIsICJzY2hvb2wiOiAiMjggLSBzb25saSB1bXVtdGHigJhsaW0gbWFrdGFiaSIs"
    "ICJhcHBfaWQiOiAiQS0xNDQyNjU2IiwgImZ1bGxfbmFtZSI6ICJNQVJKT05BIE/igJhSSU5PVkEgU0FZRlVMTEEgUUlaSSIsICJz"
    "dWJqZWN0IjogIlJ1cyB0aWxpIChtaWxsaXkgbWFrdGFibGFyZGEpIiwgInNjb3JlIjogOTAsICJjYXRlZ29yeSI6ICJPbGl5IHRv"
    "aWZhIiwgImNlcnRfc2VyaWVzIjogIk1NVFYtUEEtTyIsICJjZXJ0X251bWJlciI6ICIwMDU1NTY4IiwgInllYXIiOiAyMDI2LCAi"
    "cGVyaW9kIjogIllhbnZhci1peXVuIn0sIHsibnVtIjogMzMsICJyZWdpb24iOiAiTmF2b2l5IHZpbG95YXRpIiwgImRpc3RyaWN0"
    "IjogIkthcm1hbmEgdHVtYW5pIiwgInNjaG9vbCI6ICIzMy1zb25saSB1bXVtdGHigJhsaW0gbWFrdGFiaSIsICJhcHBfaWQiOiAi"
    "QS0xNTM3NzAzIiwgImZ1bGxfbmFtZSI6ICJNVVJPRFVMTEEgQVNUQU5PViBaSVlBRFVMTEFZRVZJQ0giLCAic3ViamVjdCI6ICJK"
    "aXNtb25peSB0YXJiaXlhIChVbXVtdGEnbGltKSIsICJzY29yZSI6IDg2LCAiY2F0ZWdvcnkiOiAiQmlyaW5jaGkgdG9pZmEiLCAi"
    "Y2VydF9zZXJpZXMiOiAiTU1UVi1QQS1JIiwgImNlcnRfbnVtYmVyIjogIjAyNTA5NTMiLCAieWVhciI6IDIwMjYsICJwZXJpb2Qi"
    "OiAiWWFudmFyLWl5dW4ifSwgeyJudW0iOiAzNCwgInJlZ2lvbiI6ICJOYXZvaXkgdmlsb3lhdGkiLCAiZGlzdHJpY3QiOiAiS2Fy"
    "bWFuYSB0dW1hbmkiLCAic2Nob29sIjogIk5hdm9peSBSaXNpbmciLCAiYXBwX2lkIjogIkEtMTQzOTIwNyIsICJmdWxsX25hbWUi"
    "OiAiRElMTk9aQSBJU0xPTU9WQSBRVVZPTkRJUSBRSVpJIiwgInN1YmplY3QiOiAiSW5nbGl6IHRpbGkgKFVtdW10YSdsaW0pIiwg"
    "InNjb3JlIjogOTIsICJjYXRlZ29yeSI6ICJCaXJpbmNoaSB0b2lmYSIsICJjZXJ0X3NlcmllcyI6ICJNTVRWLVBBLUkiLCAiY2Vy"
    "dF9udW1iZXIiOiAiMDI0MTc4NSIsICJ5ZWFyIjogMjAyNiwgInBlcmlvZCI6ICJZYW52YXItaXl1biJ9LCB7Im51bSI6IDM1LCAi"
    "cmVnaW9uIjogIk5hdm9peSB2aWxveWF0aSIsICJkaXN0cmljdCI6ICJLYXJtYW5hIHR1bWFuaSIsICJzY2hvb2wiOiAiNCAtIHNv"
    "bmxpIElEVU0iLCAiYXBwX2lkIjogIkEtMTU0Nzk0NyIsICJmdWxsX25hbWUiOiAiSUJPRFVMTE8gSUtST01PViBGVVJRQVRPVklD"
    "SCIsICJzdWJqZWN0IjogIkppc21vbml5IHRhcmJpeWEgKFVtdW10YSdsaW0pIiwgInNjb3JlIjogODcsICJjYXRlZ29yeSI6ICJP"
    "bGl5IHRvaWZhIiwgImNlcnRfc2VyaWVzIjogIk1NVFYtUEEtTyIsICJjZXJ0X251bWJlciI6ICIwMDYxMTA3IiwgInllYXIiOiAy"
    "MDI2LCAicGVyaW9kIjogIllhbnZhci1peXVuIn0sIHsibnVtIjogMzYsICJyZWdpb24iOiAiTmF2b2l5IHZpbG95YXRpIiwgImRp"
    "c3RyaWN0IjogIkthcm1hbmEgdHVtYW5pIiwgInNjaG9vbCI6ICIyIC0gc29ubGkgSURVTSIsICJhcHBfaWQiOiAiQS0xNDQ4ODg4"
    "IiwgImZ1bGxfbmFtZSI6ICJESUxPUk9NIE5JR01BVE9WQSBBWklNT1ZOQSIsICJzdWJqZWN0IjogIk9uYSB0aWxpIHZhIGFkYWJp"
    "eW90IChvyrt6YmVrIHNpbmZsYXIgdWNodW4pIiwgInNjb3JlIjogODgsICJjYXRlZ29yeSI6ICJPbGl5IHRvaWZhIiwgImNlcnRf"
    "c2VyaWVzIjogIk1NVFYtUEEtTyIsICJjZXJ0X251bWJlciI6ICIwMDU1OTUxIiwgInllYXIiOiAyMDI2LCAicGVyaW9kIjogIllh"
    "bnZhci1peXVuIn0sIHsibnVtIjogMzcsICJyZWdpb24iOiAiTmF2b2l5IHZpbG95YXRpIiwgImRpc3RyaWN0IjogIkthcm1hbmEg"
    "dHVtYW5pIiwgInNjaG9vbCI6ICIxOSAtIHNvbmxpIHVtdW10YeKAmGxpbSBtYWt0YWJpIiwgImFwcF9pZCI6ICJBLTE0Nzc5NTYi"
    "LCAiZnVsbF9uYW1lIjogIlNIRVJaT0QgU0hPRElZRVYgTUFYTVVESk9OIE/igJhH4oCYTEkiLCAic3ViamVjdCI6ICJGaXppa2Ei"
    "LCAic2NvcmUiOiA4NiwgImNhdGVnb3J5IjogIk9saXkgdG9pZmEiLCAiY2VydF9zZXJpZXMiOiAiTU1UVi1QQS1PIiwgImNlcnRf"
    "bnVtYmVyIjogIjAwNTc3MzEiLCAieWVhciI6IDIwMjYsICJwZXJpb2QiOiAiWWFudmFyLWl5dW4ifSwgeyJudW0iOiAzOCwgInJl"
    "Z2lvbiI6ICJOYXZvaXkgdmlsb3lhdGkiLCAiZGlzdHJpY3QiOiAiS2FybWFuYSB0dW1hbmkiLCAic2Nob29sIjogIjE5IC0gc29u"
    "bGkgdW11bXRh4oCYbGltIG1ha3RhYmkiLCAiYXBwX2lkIjogIkEtMTU0MzQyMyIsICJmdWxsX25hbWUiOiAiTUFGVFVOQSBFU0hR"
    "T0JJTE9WQSBGQVJYT0QgUUlaSSIsICJzdWJqZWN0IjogIk9uYSB0aWxpIHZhIGFkYWJpeW90IChvyrt6YmVrIHNpbmZsYXIgdWNo"
    "dW4pIiwgInNjb3JlIjogODYsICJjYXRlZ29yeSI6ICJPbGl5IHRvaWZhIiwgImNlcnRfc2VyaWVzIjogIk1NVFYtUEEtTyIsICJj"
    "ZXJ0X251bWJlciI6ICIwMDYwODkxIiwgInllYXIiOiAyMDI2LCAicGVyaW9kIjogIllhbnZhci1peXVuIn1dfTsKbGV0IEFUVF9E"
    "QVRBID0gRU1CRURERURfQVRURVNUQVRJT047CmNvbnN0IFNDSE9PTFMgPSBBcnJheS5mcm9tKHtsZW5ndGg6IDMzfSwgKF8sIGkp"
    "ID0+IGAke2kgKyAxfS1tYWt0YWJgKTsKCi8vIDQwLXF1ZXN0aW9uIExlYWRlcnNoaXAgYmFuayAoY292ZXJzIHF1YWxpdHksIFBy"
    "ZXNpZGVudGlhbCBkZWNyZWVzLCByZWZvcm1zLCBwZWRhZ29neS9wc3ljaG9sb2d5LCBjb21tdW5pY2F0aW9uIGN1bHR1cmUpCmNv"
    "bnN0IExFQURFUlNISVBfQkFOSyA9IFsKICBbIlRhJ2xpbSBzaWZhdGkiLCAiTWFrdGFiZGEgdGEnbGltIHNpZmF0aW5pIG9zaGly"
    "aXNobmluZyBlbmcgc2FtYXJhbGkgdGl6aW1saSB5b25kYXNodXZpIHFheXNpPyIsICJPJ3F1diBuYXRpamFsYXJpbmkgbXVudGF6"
    "YW0gbW9uaXRvcmluZyBxaWxpc2gsIG8ncWl0dXZjaGlsYXJuaSBtZXRvZGlrIHFvJ2xsYWItcXV2dmF0bGFzaCB2YSBpbmRpdmlk"
    "dWFsIHJpdm9qbGFuaXNoIHJlamFzaW5pIHl1cml0aXNoIiwgWyJGYXFhdCB5YWt1bml5IGhpc29ib3RsYXJuaSBrbydwYXl0aXJp"
    "c2giLCAiQmFyY2hhIHNpbmZsYXJnYSBiaXIgeGlsIGphem8gY2hvcmFzaSBxbydsbGFzaCIsICJEYXJzIHRhaGxpbGxhcmluaSBi"
    "ZWtvciBxaWxpc2giXV0sCiAgWyJQcmV6aWRlbnQgcWFyb3IgdmEgZmFybW9ubGFyaSIsICJPJ3piZWtpc3RvbmRhIHRhJ2xpbSB0"
    "aXppbWluaSBpc2xvaCBxaWxpc2hnYSBvaWQgUHJlemlkZW50IGZhcm1vbmxhcmluaW5nIGJvc2ggbWFxc2FkaSBuaW1hPyIsICJU"
    "YSdsaW0gc2lmYXRpbmkgeGFscWFybyBzdGFuZGFydGxhcmdhIG9saWIgY2hpcWlzaCwgcGVkYWdvZyBudWZ1emluaSBvc2hpcmlz"
    "aCB2YSByYXFhbWxpIGJvc2hxYXJ1dm5pIGpvcml5IGV0aXNoIiwgWyJGYXFhdCBxb2cnb3ogaHVqamF0IGF5bGFuaXNoaW5pIG9z"
    "aGlyaXNoIiwgIkRhcnMgc29hdGxhcmluaSBxaXNxYXJ0aXJpc2giLCAiQmFyY2hhIG1ha3RhYmxhcm5pIHlvcGlzaCJdXSwKICBb"
    "IlRhJ2xpbSBpc2xvaG90bGFyaSIsICJaYW1vbmF2aXkgbWFrdGFiZGEgYmFob2xhc2ggaXNsb2hvdGxhcmluaW5nIGFzb3NpeSB0"
    "YW1veWlsaSBxYXlzaT8iLCAiRm9ybWF0aXYgdmEga3JpdGVyaWFsIChtZXpvbmxpKSBiYWhvbGFzaCBvcnFhbGkgbydxdXZjaGlu"
    "aW5nIG8nc2lzaGluaSByYWcnYmF0bGFudGlyaXNoIiwgWyJGYXFhdCB5b2RsYW5nYW4gbWF0bm5pIHNvJ3Jhc2giLCAiU2hhZmZv"
    "ZiBibydsbWFnYW4gYmFob2xhc2giLCAiTydxdXZjaGluaSBib3NocWFsYXIgYmlsYW4gc29saXNodGlyaWIga2Ftc2l0aXNoIl1d"
    "LAogIFsiUGVkYWdvZ2lrYSB2YSBwc2l4b2xvZ2l5YSIsICJPJ3NtaXJsaWsgeW9zaGlkYWdpIG8ncXV2Y2hpbGFyIGJpbGFuIGlz"
    "aGxhc2hkYSByYWhiYXIgcWF5c2kgcHNpeG9sb2dpayBvbWlsbmkgaGlzb2JnYSBvbGlzaGkga2VyYWs/IiwgIlVsYXJuaW5nIG11"
    "c3RhcWlsbGlra2EgaW50aWxpc2hpLCBvJ3otbyd6aW5pIGh1cm1hdCBxaWxpc2hpIHZhIHRlbmdkb3NobGFyIGZpa3JpZ2Egc2V6"
    "Z2lybGlnaSIsIFsiVWxhcmdhIGZhcWF0IGJ1eXJ1cSBiaWxhbiBtdXJvamFhdCBxaWxpc2giLCAiU2hheHNpeSBmaWtyaW5pIGlu"
    "b2JhdGdhIG9sbWFzbGlrIiwgIk8ncWlzaGdhIGJvJ2xnYW4gcWl6aXFpc2hpbmkgaW5rb3IgZXRpc2giXV0sCiAgWyJNdW9tYWxh"
    "IG1hZGFuaXlhdGkiLCAiTWFrdGFiIHJhaGJhcmluaW5nIG8ncWl0dXZjaGlsYXIgYmlsYW4gc29nJ2xvbSBtdWxvcW90IG1hZGFu"
    "aXlhdGkgbmltYWdhIGFzb3NsYW5hZGk/IiwgIk8nemFybyBodXJtYXQsIGFkb2xhdGxpIHRhbnFpZCwga29uc3RydWt0aXYgZmlr"
    "ci1tdWxvaGF6YSB2YSBrYXNiaXkgcW8nbGxhYi1xdXZ2YXRsYXNoZ2EiLCBbIk9tbWF2aXkgam95ZGEga2Ftc2l0aXNoZ2EiLCAi"
    "QXNvc3NpeiBib3NpbSBvJ3RrYXppc2hnYSIsICJGYXFhdCBiaXIgdG9tb25sYW1hIGJ1eXJ1cWJvemxpa2thIl1dLAogIFsiTXVv"
    "bWFsYSBtYWRhbml5YXRpIiwgIk8ncXV2Y2hpIHhhdG9nYSB5bydsIHFvJ3lnYW5kYSByYWhiYXJuaW5nIGVuZyB0bydnJ3JpIG11"
    "bm9zYWJhdGkgcWFuZGF5IGJvJ2xpc2hpIGtlcmFrPyIsICJUaW5jaCB2YSBodXJtYXQgYmlsYW4gc2FiYWJpbmkgYW5pcWxhYiwg"
    "dG8nZydyaSB4dWxvc2EgY2hpcWFyaXNoZ2EgeW8nbmFsdGlyaXNoIiwgWyJCdXR1biBzaW5mIG9sZGlkYSBoYXFvcmF0IHFpbGlz"
    "aCIsICJEYXJob2wgbWFrdGFiZGFuIGNoZXRsYXRpc2giLCAiTXVhbW1vbmkgZSd0aWJvcnNpeiBxb2xkaXJpc2giXV0sCiAgWyJU"
    "YSdsaW0gc2lmYXRpIiwgIk1ha3RhYmRhIGRhcnMgdGFobGlsaW5pbmcgYXNvc2l5IG1hcXNhZGkgbmltYT8iLCAiTydxaXR1dmNo"
    "aW5pbmcga3VjaGxpIHRvbW9ubGFyaW5pIGFuaXFsYWIsIG1ldG9kaWsgeW9yZGFtIHZhIHRhdnNpeWEgYmVyaXNoIiwgWyJGYXFh"
    "dCBrYW1jaGlsaWsgcWlkaXJpYiBqYXpvbGFzaCIsICJPJ3FpdHV2Y2hpbmkgb2JybydzaXpsYW50aXJpc2giLCAiSGlzb2JvdCB1"
    "Y2h1biBpbXpvIHlpZydpc2giXV0sCiAgWyJQcmV6aWRlbnQgcWFyb3IgdmEgZmFybW9ubGFyaSIsICJQZWRhZ29nIGthZHJsYXJu"
    "aW5nIG1hbGFrYSB0b2lmYXNpbmkgb3NoaXJpc2ggdmEgdXN0YW1hIGJlbGdpbGFzaCB0aXppbWluaW5nIGFoYW1peWF0aSBuaW1h"
    "ZGE/IiwgIk8ncWl0dXZjaGlsYXJuaW5nIGRvaW1peSBrYXNiaXkgbydzaXNoaSB2YSBzaWZhdGxpIHRhJ2xpbSBiZXJpc2hpbmkg"
    "bW9kZGl5IHJhZydiYXRsYW50aXJpc2hkYSIsIFsiU3RhamdhIHFhcmFiIGF2dG9tYXRpayBiaXIgeGlsIHRvaWZhIGJlcmlzaGRh"
    "IiwgIllvc2gga2Fkcmxhcm5pIGNoZWtsYXNoZGEiLCAiUmFxb2JhdG5pIHlvJ3FvdGlzaGRhIl1dLAogIFsiVGEnbGltIGlzbG9o"
    "b3RsYXJpIiwgIlJhcWFtbGkgdGEnbGltIHBsYXRmb3JtYWxhcmkgbWFrdGFiIGJvc2hxYXJ1dmlkYSBxYW5kYXkgaW1rb25peWF0"
    "IGJlcmFkaT8iLCAiRGF2b21hdCwgbyd6bGFzaHRpcmlzaCB2YSBwZWRhZ29nIGZhb2xpeWF0aW5pIHRlemtvciwgc2hhZmZvZiB2"
    "YSBtYSdsdW1vdGdhIGFzb3NsYW5nYW4gaG9sZGEgYm9zaHFhcmlzaCIsIFsiTydxaXR1dmNoaSBpc2hpbmkgYnV0dW5sYXkgdG8n"
    "eHRhdGlzaCIsICJRb2cnb3oganVybmFsbGFybmkga28ncGF5dGlyaXNoIiwgIk90YS1vbmFsYXIgYmlsYW4gYWxvcWFuaSB1emlz"
    "aCJdXSwKICBbIlBlZGFnb2dpa2EgdmEgcHNpeG9sb2dpeWEiLCAiSmFtb2FkYSBwc2l4b2xvZ2lrIHhhdmZzaXpsaWsgbXVoaXRp"
    "bmkgeWFyYXRpc2ggbmltYW5pIHRhJ21pbmxheWRpPyIsICJYb2RpbWxhcm5pbmcgeWFuZ2kgZydveWFsYXJuaSBlcmtpbiB0YWts"
    "aWYgcWlsaXNoaSwgaXNob25jaCB2YSBzYW1hcmFsaSBoYW1rb3JsaWdpbmkiLCBbIlFvJ3JxdXYgdmEgc3VrdXQgbXVoaXRpbmki"
    "LCAiR3VydWhib3psaWtuaSIsICJLYWRybGFyIHFvJ25pbXNpemxpZ2luaSJdXSwKICBbIlRhJ2xpbSBzaWZhdGkiLCAiRmFuIG9s"
    "aW1waWFkYWxhcmkgdmEgbWlsbGl5IHNlcnRpZmlrYXRnYSB0YXl5b3JsYXNoZGEgbWFrdGFiIHJhaGJhcmkgbmltYSBxaWxpc2hp"
    "IGtlcmFrPyIsICJJcXRpZG9ybGkgbydxdXZjaGlsYXIgdmEgdGFqcmliYWxpIHVzdG96bGFyIHVjaHVuIG1hcXNhZGxpIGRhc3R1"
    "ciBoYW1kYSBzaGFyb2l0IHlhcmF0aXNoIiwgWyJGYXFhdCBpbXRpaG9uIGt1bmkgZSd0aWJvciBiZXJpc2giLCAiRmFxYXQgYml0"
    "dGEgZmFuIG8ncWl0dXZjaGlzaWdhIHl1a2xhc2giLCAiUW8nc2hpbWNoYSBtYXNoZyd1bG90bGFybmkgdGFxaXFsYXNoIl1dLAog"
    "IFsiTXVvbWFsYSBtYWRhbml5YXRpIiwgIk90YS1vbmEgbm9yb3ppbGlrIGJpbGFuIG1ha3RhYmdhIGtlbGdhbmRhIHJhaGJhciBx"
    "YW5kYXkgeW8nbCB0dXRpc2hpIGxvemltPyIsICJEaXFxYXQgYmlsYW4gdGluZ2xhYiwgaGlzc2l5b3RsYXJnYSBiZXJpbG1hc2Rh"
    "biBmYWt0bGFybmkgbydyZ2FuaXNoIHZhIGFkb2xhdGxpIHllY2hpbSB0YWtsaWYgcWlsaXNoIiwgWyJCYWhzbGFzaGliIG92b3og"
    "a28ndGFyaXNoIiwgIk1ha3RhYmRhbiBjaGlxYXJpYiB5dWJvcmlzaCIsICJBeWJkb3JuaSBkYXJob2wgamF6b2xhc2huaSB2YSdk"
    "YSBxaWxpc2giXV0sCiAgWyJUYSdsaW0gaXNsb2hvdGxhcmkiLCAiSW5rbHl1eml2IHRhJ2xpbW5pIG1ha3RhYmRhIGpvcml5IGV0"
    "aXNoZGEgcmFoYmFybmluZyBiaXJpbmNoaSB2YXppZmFzaSBxYXlzaT8iLCAiUXVsYXkgbXVoaXQsIHBlZGFnb2dpayB0YXl5b3Jn"
    "YXJsaWsgdmEgYmFyY2hhIGJvbGFsYXJnYSB0ZW5nIGlta29uaXlhdCB5YXJhdGlzaCIsIFsiTWF4c3VzIGVodGl5b2psaSBib2xh"
    "bGFybmkgcmFkIGV0aXNoIiwgIlVsYXIgYmlsYW4gYWxvcWEgcWlsbWFzbGlrIiwgIk90YS1vbmFsYXJkYW4gYXJpemEgdGFsYWIg"
    "cWlsbWFzbGlrIl1dLAogIFsiUGVkYWdvZ2lrYSB2YSBwc2l4b2xvZ2l5YSIsICJNb3RpdmF0c2l5YSBuYXphcml5YXNpZ2Ega28n"
    "cmEgbydxaXR1dmNoaW5pbmcgdXpvcSBtdWRkYXRsaSBzYW1hcmFkb3JsaWdpbmkgZW5nIGtvJ3AgbmltYSBvc2hpcmFkaT8iLCAi"
    "S2FzYml5IGUndGlyb2YsIHJpdm9qbGFuaXNoIGlta29uaXlhdGksIGFkb2xhdGxpIGJhaG8gdmEgc29nJ2xvbSBtdWhpdCIsIFsi"
    "RG9pbWl5IGphcmltYSB2YSB0YWhkaWQiLCAiTWFxc2Fkc2l6IG1hamxpc2xhciIsICJIYWRkYW4gdGFzaHFhcmkgYnl1cm9rcmF0"
    "aXlhIl1dLAogIFsiVGEnbGltIHNpZmF0aSIsICJPJ3FpdHV2Y2hpbGFyIG8ncnRhc2lkYSB0YWpyaWJhIGFsbWFzaGlzaCAobWVu"
    "dG9ybGlrKSB0aXppbWkgbmltYWdhIHhpem1hdCBxaWxhZGk/IiwgIllvc2ggcGVkYWdvZ2xhcm5pIHRleiBtb3NsYXNodGlyaXNo"
    "IHZhIG1ha3RhYmRhIHVtdW1peSBkYXJzIHNpZmF0aW5pIGtvJ3RhcmlzaGdhIiwgWyJGYXFhdCBodWpqYXQgdG8nbGRpcmlzaGdh"
    "IiwgIk8ncWl0dXZjaGlsYXIgbydydGFzaWRhIHppZGRpeWF0Z2EiLCAiRGFyc2xhcm5pIHFvbGRpcmlzaGdhIl1dCl07CgovLyAx"
    "NSByZWFsIHNpdHVhdGlvbmFsIGNhc2Utc3R1ZGllcyBtYXBwZWQgdG8gNSBsZWFkZXJzaGlwIGNvbXBldGVuY2llcwpjb25zdCBT"
    "SVRVQVRJT05BTF9DQVNFUyA9IFsKICBbIkJvc2hxYXJ1diB2YSBxYXJvciBxYWJ1bCBxaWxpc2giLCAiQ2hvcmFrIHlha3VuaWRh"
    "IDktc2luZmxhcmRhIG1hdGVtYXRpa2EgYm8neWljaGEgbyd6bGFzaHRpcmlzaCAyNSUgZ2EgdHVzaGliIGtldGRpLiBCaXJpbmNo"
    "aSBxYWRhbWluZ2l6PyIsICJTYWJhYmxhcm5pIHRhaGxpbCBxaWxpYiAoZGFycyBrdXphdHV2aSwgZGlhZ25vc3Rpa2EsIG1hdnp1"
    "bGFyIGtlc2ltaSksIG8ncWl0dXZjaGkgYmlsYW4gcW8nc2hpbWNoYSBpbmRpdmlkdWFsIHJlamEgdHV6aXNoIiwgWyJPJ3FpdHV2"
    "Y2hpZ2EgZGFyaG9sIGhheWZzYW4gZSdsb24gcWlsaXNoIiwgIkJhaG9sYXJuaSBzdW4naXkga28ndGFyaXNobmkgc28ncmFzaCIs"
    "ICJLZXlpbmdpIGNob3Jha25pIGt1dGlzaCJdXSwKICBbIk11bG9xb3QgbWFkYW5peWF0aSIsICJUYWpyaWJhbGkgbydxaXR1dmNo"
    "aSB2YSB5b3NoIHBlZGFnb2cgbydydGFzaWRhIGRhcnMgbWV0b2RpIGJvcmFzaWRhIGtlbGlzaG1vdmNoaWxpayB5dXogYmVyZGku"
    "IFFhbmRheSBoYWwgcWlsYXNpej8iLCAiSGFyIGlra2FsYXNpbmkgYWxvaGlkYSB2YSBiaXJnYSB0aW5nbGFiLCBvJ3F1dmNoaSBt"
    "YW5mYWF0aSB1c3R1dm9ybGlnaWRhIG9jaGlxIGRhcnMgdmEgdGFqcmliYSBhbG1hc2h1diBvcnFhbGkgeWFyYXNodGlyaXNoIiwg"
    "WyJGYXFhdCB0YWpyaWJhbGkgbydxaXR1dmNoaW5pIHlvcWxhc2giLCAiSWtrYWxhc2luaSBoYW0geWlnJ2lsaXNoZGEgdGFucWlk"
    "IHFpbGlzaCIsICJBcmFsYXNobWFzbGlrIl1dLAogIFsiUW9udW5jaGlsaWsgdmEgYWRvbGF0IiwgIk90YS1vbmEgZmFyemFuZGln"
    "YSBhc29zc2l6IHl1cW9yaSBiYWhvIHFvJ3lpc2huaSBpbHRpbW9zIHFpbGRpLiBRYXJvcmluZ2l6PyIsICJNZXpvbmxpIGJhaG9s"
    "YXNoIHZhIHFvbnVuaXkgdGFsYWJsYXJuaSB4dXNobXVvbWFsYWxpayBiaWxhbiB0dXNodW50aXJpYiwgYm9sYWdhIHJlYWwgYmls"
    "aW0gb2xpc2hkYSB5b3JkYW0gYmVyaXNobmkgdGFrbGlmIHFpbGlzaCIsIFsiSWx0aW1vc2luaSBxb25kaXJpc2giLCAiT3RhLW9u"
    "YSBiaWxhbiBxbydwb2wgZ2FwbGFzaGlzaCIsICJPJ3FpdHV2Y2hpZ2EgYm9zaW0gbyd0a2F6aXNoIl1dLAogIFsiUGVkYWdvZ2lr"
    "LXBzaXhvbG9naWsgeW9uZGFzaHV2IiwgIlNpbmZkYSBpbGdhcmkgZmFvbCBibydsZ2FuIG8ncXV2Y2hpIHNvJ25nZ2kgMiBoYWZ0"
    "YWRhIGRhcnNsYXJnYSBxaXppcW1heSwgeW9sZydpemxhbmliIHFvbGRpLiBIYXJha2F0aW5naXo/IiwgIk1ha3RhYiBwc2l4b2xv"
    "Z2kgdmEgc2luZiByYWhiYXJpIGJpbGFuIG5vemlrIHN1aGJhdCBvJ3RrYXppYiwgc2FiYWJpbmkgYW5pcWxhc2ggdmEgcW8nbGxh"
    "Yi1xdXZ2YXRsYXNoIiwgWyJIYW1tYW5pbmcgb2xkaWRhIHRhbmJlaCBiZXJpc2giLCAiQmFob3NpbmkgcGFzYXl0aXJpYiBxbyd5"
    "aXNoIiwgIkUndGlib3IgYmVybWFzbGlrIl1dLAogIFsiSW5xaXJvem5pIGJvc2hxYXJpc2giLCAiSWp0aW1vaXkgdGFybW9xZGEg"
    "bWFrdGFiZGFnaSBraWNoaWsgamFuamFsIHZpZGVvc2kgdGFycWFsYSBib3NobGFkaS4gRW5nIHRvJ2cncmkgdGV6a29yIGNob3Jh"
    "PyIsICJWYXppeWF0bmkgZGFyaG9sIHRla3NoaXJpYiwgZmFrdGxhciBhc29zaWRhIG90YS1vbmFsYXIgdmEgbWFzJ3VsIG9yZ2Fu"
    "bGFyIGJpbGFuIG11bG9xb3QgbydybmF0aXNoIGhhbWRhIHJhc21peSB4b2xpcyBtdW5vc2FiYXQgYmlsZGlyaXNoIiwgWyJWaWRl"
    "b25pIHlhc2hpcmlzaGdhIHVyaW5pc2giLCAiSGFtbWEgYXlibmkgYml0dGEgbydxdXZjaGlnYSB5dWtsYXNoIiwgIk1ha3RhYiBk"
    "YXJ2b3phc2luaSB5b3BpYiBxbyd5aXNoIl1dLAogIFsiQm9zaHFhcnV2IHZhIHFhcm9yIHFhYnVsIHFpbGlzaCIsICJNYWt0YWJk"
    "YSB5YW5naSByYXFhbWxpIGp1cm5hbCBqb3JpeSBldGlsZ2FuZGEgYmlyIG5lY2hhIG8ncWl0dXZjaGkgcWFyc2hpbGlrIGJpbGRp"
    "cmRpLiBRYW5kYXkgeW8nbCB0dXRhc2l6PyIsICJBbWFsaXkgc2VtaW5hciB0YXNoa2lsIGV0aWIsIHVzdG96LXNob2dpcmQgYXNv"
    "c2lkYSB0ZXhuaWsgeW9yZGFtIHZhIGJvc3FpY2htYS1ib3NxaWNoIG1vc2xhc2h1diByZWphc2luaSBiZXJpc2giLCBbIlFhcnNo"
    "aWxpayBxaWxnYW5sYXJuaSBpc2hkYW4gYm8nc2hhdGlzaCBiaWxhbiBxbydycWl0aXNoIiwgIlRpemltbmkgYnV0dW5sYXkgYmVr"
    "b3IgcWlsaXNoIiwgIkZhcWF0IHlvc2hsYXJnYSB0b3BzaGlyaXNoIl1dLAogIFsiTXVsb3FvdCBtYWRhbml5YXRpIiwgIkphbW9h"
    "IHlpZydpbGlzaGlkYSBiaXIgbydxaXR1dmNoaSByYWhiYXIgcWFyb3JpZ2EgbmlzYmF0YW4ga2Vza2luLCBhbW1vIG8ncmlubGkg"
    "dGFrbGlmIGJpbGRpcmRpLiBSZWFrc2l5YW5naXo/IiwgIlRha2xpZiB1Y2h1biBtaW5uYXRkb3JjaGlsaWsgYmlsZGlyaWIsIHVu"
    "aSBvY2hpcSBtdWhva2FtYWdhIHFvJ3lpc2ggdmEgZm95ZGFsaSBxaXNtaW5pIGFtYWxnYSBvc2hpcmlzaCIsIFsiU28nemluaSBi"
    "bydsaWIsIGppbSBibydsaXNobmkgdGFsYWIgcWlsaXNoIiwgIlVuZ2EgbmlzYmF0YW4gc2hheHNpeSBhZG92YXQgc2FxbGFzaCIs"
    "ICJZaWcnaWxpc2huaSB0byd4dGF0aXNoIl1dLAogIFsiUW9udW5jaGlsaWsgdmEgYWRvbGF0IiwgIkF0dGVzdGF0c2l5YSBvbGRp"
    "ZGFuIGlra2kgbydxaXR1dmNoaSBkYXJzIHNvYXRsYXJpbmkgdGFxc2ltbGFzaGRhIGFkb2xhdHNpemxpayBibydsZ2FuaW5pIGF5"
    "dGRpLiBRYW5kYXkgaGFsIHFpbGFzaXo/IiwgIlNvYXQgdGFxc2ltb3RpbmkgbWFsYWthLCBuYXRpamEgdmEgc2hhZmZvZiBtZXpv"
    "bmxhciBhc29zaWRhIG9jaGlxIGtvbWlzc2l5YSBiaWxhbiBxYXl0YSB0ZWtzaGlyaXNoIiwgWyJPJ3ogeG9oaXNoaW5naXpnYSBr"
    "bydyYSB5b3BpcSBxYXJvciBjaGlxYXJpc2giLCAiU2hpa295YXRuaSBlJ3RpYm9yc2l6IHFvbGRpcmlzaCIsICJUYXNvZGlmaXkg"
    "dGFxc2ltbGFzaCJdXSwKICBbIlBlZGFnb2dpay1wc2l4b2xvZ2lrIHlvbmRhc2h1diIsICJZYW5naSBrZWxnYW4gbydxdXZjaGkg"
    "c2luZiBqYW1vYXNpZ2EgcW8nc2hpbGEgb2xtYXlhcHRpIHZhIHRhbmFmZnVzZGEgeW9sZydpeiB5dXJpYmRpLiBZZWNoaW1pbmdp"
    "ej8iLCAiU2luZiByYWhiYXJpIGJpbGFuIGphbW9hdml5IGxveWloYSB2YSBkbydzdG9uYSBtdWhpdCB5YXJhdHV2Y2hpIG1hc2hn"
    "J3Vsb3RsYXIgdGFzaGtpbCBldGlzaCIsIFsiTyd6IGhvbGlnYSB0YXNobGFiIHFvJ3lpc2giLCAiQm9zaHFhIG1ha3RhYmdhIG8n"
    "dGthemlzaG5pIG1hc2xhaGF0IGJlcmlzaCIsICJPdGEtb25hc2lnYSBzaGlrb3lhdCBxaWxpc2giXV0sCiAgWyJJbnFpcm96bmkg"
    "Ym9zaHFhcmlzaCIsICJRaXNoIGt1bmlkYSBtYWt0YWIgaXNpdGlzaCB0aXppbWlkYSBub3NvemxpayB5dXogYmVyZGkuIEJpcmlu"
    "Y2hpIG5hdmJhdGRhIG5pbWEgcWlsYXNpej8iLCAiTydxdXZjaGlsYXIgeGF2ZnNpemxpZ2kgdmEgc29nJ2xpZydpbmkgdGEnbWlu"
    "bGFiLCB0ZWdpc2hsaSB4aXptYXRsYXJnYSB4YWJhciBiZXJpc2ggdmEgZGFycyBqYXJheW9uaW5pIHhhdmZzaXogcmVqaW1kYSBx"
    "YXl0YSB0YXNoa2lsIGV0aXNoIiwgWyJIZWNoIGtpbWdhIHhhYmFyIGJlcm1hc2RhbiBrdXRpc2giLCAiQm9sYWxhcm5pIHNvdnVx"
    "IHNpbmZkYSB1c2hsYWIgdHVyaXNoIiwgIkJhcmNoYSBodWpqYXRsYXJuaSB5YXNoaXJpc2giXV0sCiAgWyJCb3NocWFydXYgdmEg"
    "cWFyb3IgcWFidWwgcWlsaXNoIiwgIk1ha3RhYmRhIDMgdGEgZmFuIGJvJ3lpY2hhIG8ncXV2Y2hpbGFyIG9saW1waWFkYWRhIHFh"
    "dG5hc2hpc2hkYW4gdm96IGtlY2h5YXB0aS4gUWFuZGF5IGNob3JhIGtvJ3Jhc2l6PyIsICJUYXl5b3JnYXJsaWsgc2lmYXRpbmks"
    "IG8ncWl0dXZjaGkgeXVrbGFtYXNpbmkgdmEgbydxdXZjaGlsYXIgbW90aXZhdHNpeWFzaW5pIG8ncmdhbmliLCBxaXppcWFybGkg"
    "cW8nbGxhYi1xdXZ2YXRsb3YgdGl6aW1pbmkgeW8nbGdhIHFvJ3lpc2giLCBbIk1hamJ1cmFuIHJvJ3l4YXRnYSB5b3ppYiBxbyd5"
    "aXNoIiwgIk9saW1waWFkYWRhbiBidXR1bmxheSB2b3oga2VjaGlzaCIsICJGYXFhdCBlJ2xvbiBvc2liIHFvJ3lpc2giXV0sCiAg"
    "WyJNdWxvcW90IG1hZGFuaXlhdGkiLCAiTydxaXR1dmNoaSBrYXNiaXkgY2hhcmNob3EgKGJ1cm5vdXQpIHNhYmFibGkgYXNhYml5"
    "IGJvJ2xpYiBxb2xkaSB2YSBvdGEtb25hZGFuIGUndGlyb3ogdHVzaGRpLiBZb25kYXNodXZpbmdpej8iLCAiUW8nbGxhYi1xdXZ2"
    "YXRsb3ZjaGkgc2hheHNpeSBzdWhiYXQgbyd0a2F6aWIsIHl1a2xhbWFzaW5pIG11dm96YW5hdGxhc2h0aXJpc2ggdmEgcHNpeG9s"
    "b2dpayB5b3JkYW0gdGFrbGlmIHFpbGlzaCIsIFsiSmFtb2Egb2xkaWRhIGphem9sYXNoIiwgIkhlY2ggbmFyc2EgcWlsbWFzbGlr"
    "IiwgIk90YS1vbmFuaSBheWJsYXNoIl1dLAogIFsiUW9udW5jaGlsaWsgdmEgYWRvbGF0IiwgIlRla3NoaXJ1diBwYXl0aWRhIGF5"
    "cmltIGh1amphdGxhcmRhIGtpY2hpayBrYW1jaGlsaWsgYW5pcWxhbmRpLiBSYWhiYXIgc2lmYXRpZGEgcG96aXRzaXlhbmdpej8i"
    "LCAiS2FtY2hpbGlrbmkgb2NoaXEgdGFuIG9saWIsIG1hcyd1bGxhciBiaWxhbiBiZWxnaWxhbmdhbiBtdWRkYXRkYSB0aXppbWxp"
    "IGJhcnRhcmFmIGV0aXNoIHJlamFzaW5pIGJhamFyaXNoIiwgWyJIdWpqYXRsYXJuaSBzb3h0YWxhc2h0aXJpc2giLCAiQmFyY2hh"
    "IGF5Ym5pIGJvc2hxYWxhcmdhIGFnJ2RhcmlzaCIsICJUZWtzaGlydXZjaGlsYXIgYmlsYW4gamFuamFsbGFzaGlzaCJdXSwKICBb"
    "IlBlZGFnb2dpay1wc2l4b2xvZ2lrIHlvbmRhc2h1diIsICJTaW5mZGEgaW50aXpvbSBidXppbGlzaGkgdGV6LXRleiBrdXphdGls"
    "eWFwdGksIGxla2luIGRhcnMgc2lmYXRpZGEgaGFtIHN1c3RsaWsgYm9yLiBBc29zaXkgZSd0aWJvciBuaW1hZ2EgcWFyYXRpbGFk"
    "aT8iLCAiSW50ZXJmYW9sIGRhcnMgbWV0b2RsYXJpLCBhbmlxIHNpbmYgcW9pZGFsYXJpIHZhIG8ncXV2Y2hpbGFybmluZyBkYXJz"
    "Z2EgcWl6aXFpc2hpbmkgb3NoaXJpc2hnYSIsIFsiSGFyIGt1bmkgamF6b2xhciBzb25pbmkgb3NoaXJpc2hnYSIsICJTaW5mbmkg"
    "dGFycWF0aWIgeXVib3Jpc2hnYSIsICJEYXJzbmkgZmFxYXQgbXVzdGFxaWwgeW96aXNoZ2Egbyd0a2F6aXNoZ2EiXV0sCiAgWyJJ"
    "bnFpcm96bmkgYm9zaHFhcmlzaCIsICJJbXRpaG9uIHBheXRpZGEgdGV4bmlrIG5vc296bGlrIHNhYmFibGkgZWxla3RyIHV6aWxp"
    "YiBxb2xkaS4gSGFyYWthdGluZ2l6PyIsICJUaW5jaGxpa25pIHNhcWxhYiwgemF4aXJhIHF1dnZhdC9yZWphIGJvJ3lpY2hhIHZh"
    "cXRuaSBhZG9sYXRsaSBxYXlkIGV0aXNoIHZhIGJhcmNoYSBpc2h0aXJva2NoaWxhcmdhIHRlbmcgc2hhcm9pdG5pIHRhJ21pbmxh"
    "c2giLCBbIlZhaGltYSBrbyd0YXJpYiBpbXRpaG9ubmkgYmVrb3IgcWlsaXNoIiwgIk5hdGlqYWxhcm5pIHRheG1pbmFuIHlvemlz"
    "aCIsICJRYXl0YSB0ZWtzaGlydXZzaXogeWFrdW5sYXNoIl1dCl07CgpmdW5jdGlvbiBoYXNoU3RyaW5nKHN0cikgewogIGxldCBo"
    "ID0gMjE2NjEzNjI2MSA+Pj4gMDsKICBmb3IgKGxldCBpID0gMDsgaSA8IHN0ci5sZW5ndGg7IGkrKykgewogICAgaCBePSBzdHIu"
    "Y2hhckNvZGVBdChpKTsKICAgIGggPSBNYXRoLmltdWwoaCwgMTY3Nzc2MTkpOwogIH0KICByZXR1cm4gaCA+Pj4gMDsKfQpmdW5j"
    "dGlvbiBtdWxiZXJyeTMyKGEpIHsKICByZXR1cm4gZnVuY3Rpb24oKSB7CiAgICBsZXQgdCA9IGEgKz0gMHg2RDJCNzlGNTsKICAg"
    "IHQgPSBNYXRoLmltdWwodCBeICh0ID4+PiAxNSksIHQgfCAxKTsKICAgIHQgXj0gdCArIE1hdGguaW11bCh0IF4gKHQgPj4+IDcp"
    "LCB0IHwgNjEpOwogICAgcmV0dXJuICgodCBeICh0ID4+PiAxNCkpID4+PiAwKSAvIDQyOTQ5NjcyOTY7CiAgfTsKfQpmdW5jdGlv"
    "biBzaHVmZmxlU2VlZGVkKGFyciwgcm5nKSB7CiAgY29uc3QgYSA9IGFyci5zbGljZSgpOwogIGZvciAobGV0IGkgPSBhLmxlbmd0"
    "aCAtIDE7IGkgPiAwOyBpLS0pIHsKICAgIGNvbnN0IGogPSBNYXRoLmZsb29yKHJuZygpICogKGkgKyAxKSk7CiAgICBbYVtpXSwg"
    "YVtqXV0gPSBbYVtqXSwgYVtpXV07CiAgfQogIHJldHVybiBhOwp9CgpsZXQgY3VycmVudERpcmVjdG9yID0gSlNPTi5wYXJzZShs"
    "b2NhbFN0b3JhZ2UuZ2V0SXRlbSgia2FybWFuYV9kaXJlY3Rvcl91c2VyIikgfHwgIm51bGwiKTsKbGV0IGN1cnJlbnRUZXN0ID0g"
    "bnVsbDsKbGV0IHRpbWVySW50ZXJ2YWwgPSBudWxsOwpsZXQgY29tYmluZWREYXRhID0gW107CmxldCByZXNSb2xlRmlsdGVyID0g"
    "ImFsbCI7CgpmdW5jdGlvbiBpbml0KCkgewogIGNvbnN0IHNlbCA9IGRvY3VtZW50LmdldEVsZW1lbnRCeUlkKCJyZWdTY2hvb2wi"
    "KTsKICBTQ0hPT0xTLmZvckVhY2gocyA9PiBzZWwuaW5uZXJIVE1MICs9IGA8b3B0aW9uIHZhbHVlPSIke3N9Ij4ke3N9PC9vcHRp"
    "b24+YCk7CiAgZmV0Y2goIi9hcGkvYXR0ZXN0YXRpb24tZGF0YSIpLnRoZW4ociA9PiByLm9rID8gci5qc29uKCkgOiBudWxsKS50"
    "aGVuKGQgPT4gewogICAgaWYgKGQgJiYgZC5zY2hvb2xzKSBBVFRfREFUQSA9IGQ7CiAgfSkuY2F0Y2goKCkgPT4ge30pOwogIGlm"
    "IChjdXJyZW50RGlyZWN0b3IpIHNob3dIb21lKCk7Cn0KCmZ1bmN0aW9uIHNob3dSZWcoKSB7CiAgaGlkZUFsbCgpOwogIGRvY3Vt"
    "ZW50LmdldEVsZW1lbnRCeUlkKCJyZWdWaWV3IikuY2xhc3NMaXN0LnJlbW92ZSgiaGlkZGVuIik7CiAgaWYgKGN1cnJlbnREaXJl"
    "Y3RvcikgewogICAgZG9jdW1lbnQuZ2V0RWxlbWVudEJ5SWQoInJlZ05hbWUiKS52YWx1ZSA9IGN1cnJlbnREaXJlY3Rvci5mdWxs"
    "X25hbWU7CiAgICBkb2N1bWVudC5nZXRFbGVtZW50QnlJZCgicmVnU2Nob29sIikudmFsdWUgPSBjdXJyZW50RGlyZWN0b3Iuc2No"
    "b29sOwogIH0KfQoKZnVuY3Rpb24gc3VibWl0UmVnKGUpIHsKICBlLnByZXZlbnREZWZhdWx0KCk7CiAgY29uc3QgZnVsbF9uYW1l"
    "ID0gZG9jdW1lbnQuZ2V0RWxlbWVudEJ5SWQoInJlZ05hbWUiKS52YWx1ZS50cmltKCk7CiAgY29uc3Qgc2Nob29sID0gZG9jdW1l"
    "bnQuZ2V0RWxlbWVudEJ5SWQoInJlZ1NjaG9vbCIpLnZhbHVlOwogIGNvbnN0IHRnVWlkID0gKHdpbmRvdy5UZWxlZ3JhbSAmJiBU"
    "ZWxlZ3JhbS5XZWJBcHAgJiYgVGVsZWdyYW0uV2ViQXBwLmluaXREYXRhVW5zYWZlICYmIFRlbGVncmFtLldlYkFwcC5pbml0RGF0"
    "YVVuc2FmZS51c2VyKQogICAgPyBUZWxlZ3JhbS5XZWJBcHAuaW5pdERhdGFVbnNhZmUudXNlci5pZCA6IG51bGw7CiAgY29uc3Qg"
    "dXNlcl9pZCA9IHRnVWlkIHx8IChjdXJyZW50RGlyZWN0b3IgJiYgY3VycmVudERpcmVjdG9yLnVzZXJfaWQpIHx8IChoYXNoU3Ry"
    "aW5nKCJkaXJ8IiArIGZ1bGxfbmFtZSArICJ8IiArIHNjaG9vbCkgJSA5MDAwMDAwMDAgKyAxMDAwMDAwMDApOwogIGN1cnJlbnRE"
    "aXJlY3RvciA9IHsgdXNlcl9pZCwgZnVsbF9uYW1lLCBzY2hvb2wsIHJvbGU6ICJkaXJla3RvciIsIHN1YmplY3Q6ICJCb3NocWFy"
    "dXYiIH07CiAgbG9jYWxTdG9yYWdlLnNldEl0ZW0oImthcm1hbmFfZGlyZWN0b3JfdXNlciIsIEpTT04uc3RyaW5naWZ5KGN1cnJl"
    "bnREaXJlY3RvcikpOwogIGZldGNoKCIvYXBpL3JlZ2lzdGVyIiwgeyBtZXRob2Q6ICJQT1NUIiwgaGVhZGVyczogeyJDb250ZW50"
    "LVR5cGUiOiAiYXBwbGljYXRpb24vanNvbiJ9LCBib2R5OiBKU09OLnN0cmluZ2lmeShjdXJyZW50RGlyZWN0b3IpIH0pLmNhdGNo"
    "KCgpID0+IHt9KTsKICBzaG93SG9tZSgpOwp9CgpmdW5jdGlvbiBoaWRlQWxsKCkgewogIGNsZWFySW50ZXJ2YWwodGltZXJJbnRl"
    "cnZhbCk7CiAgWyJyZWdWaWV3IiwgImhvbWVWaWV3IiwgInF1aXpWaWV3IiwgInN1bW1hcnlWaWV3IiwgInNjaG9vbFJlc3VsdHNW"
    "aWV3IiwgInJlc3VsdHMyMDI2VmlldyJdLmZvckVhY2goaWQgPT4gewogICAgZG9jdW1lbnQuZ2V0RWxlbWVudEJ5SWQoaWQpLmNs"
    "YXNzTGlzdC5hZGQoImhpZGRlbiIpOwogIH0pOwp9CgpmdW5jdGlvbiBzaG93SG9tZSgpIHsKICBoaWRlQWxsKCk7CiAgZG9jdW1l"
    "bnQuZ2V0RWxlbWVudEJ5SWQoImhvbWVWaWV3IikuY2xhc3NMaXN0LnJlbW92ZSgiaGlkZGVuIik7CiAgZG9jdW1lbnQuZ2V0RWxl"
    "bWVudEJ5SWQoInVzZXJQaWxsIikuY2xhc3NMaXN0LnJlbW92ZSgiaGlkZGVuIik7CiAgZG9jdW1lbnQuZ2V0RWxlbWVudEJ5SWQo"
    "InVzZXJMYWJlbCIpLnRleHRDb250ZW50ID0gYCR7Y3VycmVudERpcmVjdG9yLmZ1bGxfbmFtZX0g4oCiICR7Y3VycmVudERpcmVj"
    "dG9yLnNjaG9vbH1gOwogIGRvY3VtZW50LmdldEVsZW1lbnRCeUlkKCJob21lU2Nob29sTmFtZSIpLnRleHRDb250ZW50ID0gY3Vy"
    "cmVudERpcmVjdG9yLnNjaG9vbDsKfQoKZnVuY3Rpb24gc3RhcnREaXJlY3RvclRlc3QobW9kZSkgewogIGNvbnN0IGF0dGVtcHRL"
    "ZXkgPSBgZGlyX2NudF8ke2N1cnJlbnREaXJlY3Rvci51c2VyX2lkfV8ke21vZGV9YDsKICBjb25zdCBhdHRlbXB0Tm8gPSBwYXJz"
    "ZUludChsb2NhbFN0b3JhZ2UuZ2V0SXRlbShhdHRlbXB0S2V5KSB8fCAiMCIsIDEwKSArIDE7CiAgbG9jYWxTdG9yYWdlLnNldEl0"
    "ZW0oYXR0ZW1wdEtleSwgU3RyaW5nKGF0dGVtcHRObykpOwogIGNvbnN0IHNlZWQgPSBoYXNoU3RyaW5nKGAke2N1cnJlbnREaXJl"
    "Y3Rvci51c2VyX2lkfXwke2N1cnJlbnREaXJlY3Rvci5mdWxsX25hbWV9fCR7bW9kZX18JHthdHRlbXB0Tm99fCR7RGF0ZS5ub3co"
    "KSAlIDEwMDAwfWApOwogIGNvbnN0IHJuZyA9IG11bGJlcnJ5MzIoc2VlZCk7CiAgY29uc3QgdlRhZyA9IGBSJHsoc2VlZCAlIDg5"
    "OSkgKyAxMDB9YDsKCiAgY29uc3QgcXVlc3Rpb25zID0gW107CiAgaWYgKG1vZGUgPT09ICJsZWFkZXJzaGlwIikgewogICAgZm9y"
    "IChsZXQgaSA9IDA7IGkgPCA0MDsgaSsrKSB7CiAgICAgIGNvbnN0IFt0b3BpYywgcVRleHQsIGNvcnJlY3QsIHdyb25nc10gPSBM"
    "RUFERVJTSElQX0JBTktbaSAlIExFQURFUlNISVBfQkFOSy5sZW5ndGhdOwogICAgICBjb25zdCBvcHRzID0gc2h1ZmZsZVNlZWRl"
    "ZChbe3RleHQ6IGNvcnJlY3QsIG9rOiB0cnVlfSwgLi4ud3JvbmdzLm1hcCh3ID0+ICh7dGV4dDogdywgb2s6IGZhbHNlfSkpXSwg"
    "cm5nKTsKICAgICAgY29uc3QgcHJlZml4ID0gaSA+PSBMRUFERVJTSElQX0JBTksubGVuZ3RoID8gYFske3ZUYWd9LSR7aSsxfV0g"
    "YCA6ICIiOwogICAgICBxdWVzdGlvbnMucHVzaCh7CiAgICAgICAgYmxvY2s6IHRvcGljLCB3ZWlnaHQ6IDIuNSwgdGV4dDogYCR7"
    "cHJlZml4fSR7cVRleHR9YCwKICAgICAgICBvcHRpb25zOiBvcHRzLm1hcChvID0+IG8udGV4dCksIGNvcnJlY3RJZHg6IG9wdHMu"
    "ZmluZEluZGV4KG8gPT4gby5vayksIHVzZXJJZHg6IG51bGwKICAgICAgfSk7CiAgICB9CiAgfSBlbHNlIHsKICAgIGNvbnN0IHNo"
    "dWYgPSBzaHVmZmxlU2VlZGVkKFNJVFVBVElPTkFMX0NBU0VTLCBybmcpOwogICAgc2h1Zi5mb3JFYWNoKChbY29tcCwgcVRleHQs"
    "IGNvcnJlY3QsIHdyb25nc10sIGkpID0+IHsKICAgICAgY29uc3Qgb3B0cyA9IHNodWZmbGVTZWVkZWQoW3t0ZXh0OiBjb3JyZWN0"
    "LCBvazogdHJ1ZX0sIC4uLndyb25ncy5tYXAodyA9PiAoe3RleHQ6IHcsIG9rOiBmYWxzZX0pKV0sIHJuZyk7CiAgICAgIHF1ZXN0"
    "aW9ucy5wdXNoKHsKICAgICAgICBibG9jazogY29tcCwgd2VpZ2h0OiAxLCB0ZXh0OiBgW1Zheml5YXQgJHtpICsgMX1dICR7cVRl"
    "eHR9YCwKICAgICAgICBvcHRpb25zOiBvcHRzLm1hcChvID0+IG8udGV4dCksIGNvcnJlY3RJZHg6IG9wdHMuZmluZEluZGV4KG8g"
    "PT4gby5vayksIHVzZXJJZHg6IG51bGwKICAgICAgfSk7CiAgICB9KTsKICB9CgogIGNvbnN0IHRvdGFsU2VjID0gbW9kZSA9PT0g"
    "ImxlYWRlcnNoaXAiID8gNjAgKiA2MCA6IDMwICogNjA7CiAgY3VycmVudFRlc3QgPSB7CiAgICBtb2RlLAogICAgdGl0bGU6IG1v"
    "ZGUgPT09ICJsZWFkZXJzaGlwIiA/ICJNYWt0YWIgcmFoYmFyaSBhdHRlc3RhdHNpeWEgdGVzdGkgKDQwIHNhdm9sKSIgOiAiTWFr"
    "dGFiZGEgbXVhbW1vbGkgdmF6aXlhdCB0ZXN0aSAoMTUgc2F2b2wpIiwKICAgIHF1ZXN0aW9ucywgaW5kZXg6IDAsIHJlbWFpbmlu"
    "Z1NlYzogdG90YWxTZWMsIHN0YXJ0ZWRBdDogRGF0ZS5ub3coKQogIH07CgogIGhpZGVBbGwoKTsKICBkb2N1bWVudC5nZXRFbGVt"
    "ZW50QnlJZCgicXVpelZpZXciKS5jbGFzc0xpc3QucmVtb3ZlKCJoaWRkZW4iKTsKICBkb2N1bWVudC5nZXRFbGVtZW50QnlJZCgi"
    "cXVpelRpdGxlIikudGV4dENvbnRlbnQgPSBjdXJyZW50VGVzdC50aXRsZTsKICBkb2N1bWVudC5nZXRFbGVtZW50QnlJZCgicXVp"
    "elN1YiIpLnRleHRDb250ZW50ID0gYCR7Y3VycmVudERpcmVjdG9yLmZ1bGxfbmFtZX0g4oCiICR7Y3VycmVudERpcmVjdG9yLnNj"
    "aG9vbH1gOwogIHJlbmRlclEoKTsKICBzdGFydFRpbWVyKCk7Cn0KCmZ1bmN0aW9uIHN0YXJ0VGltZXIoKSB7CiAgY29uc3QgZWwg"
    "PSBkb2N1bWVudC5nZXRFbGVtZW50QnlJZCgicXVpelRpbWVyIik7CiAgY29uc3QgZHJhdyA9ICgpID0+IHsKICAgIGNvbnN0IG0g"
    "PSBNYXRoLmZsb29yKGN1cnJlbnRUZXN0LnJlbWFpbmluZ1NlYyAvIDYwKSwgcyA9IGN1cnJlbnRUZXN0LnJlbWFpbmluZ1NlYyAl"
    "IDYwOwogICAgZWwudGV4dENvbnRlbnQgPSBgJHtTdHJpbmcobSkucGFkU3RhcnQoMiwnMCcpfToke1N0cmluZyhzKS5wYWRTdGFy"
    "dCgyLCcwJyl9YDsKICB9OwogIGRyYXcoKTsKICB0aW1lckludGVydmFsID0gc2V0SW50ZXJ2YWwoKCkgPT4gewogICAgY3VycmVu"
    "dFRlc3QucmVtYWluaW5nU2VjLS07CiAgICBpZiAoY3VycmVudFRlc3QucmVtYWluaW5nU2VjIDw9IDApIHsgY2xlYXJJbnRlcnZh"
    "bCh0aW1lckludGVydmFsKTsgZmluaXNoVGVzdCgpOyByZXR1cm47IH0KICAgIGRyYXcoKTsKICB9LCAxMDAwKTsKfQoKZnVuY3Rp"
    "b24gcmVuZGVyUSgpIHsKICBjb25zdCB0ID0gY3VycmVudFRlc3QsIHEgPSB0LnF1ZXN0aW9uc1t0LmluZGV4XTsKICBkb2N1bWVu"
    "dC5nZXRFbGVtZW50QnlJZCgicXVpelByb2dyZXNzIikuc3R5bGUud2lkdGggPSBgJHsoKHQuaW5kZXggKyAxKSAvIHQucXVlc3Rp"
    "b25zLmxlbmd0aCkgKiAxMDB9JWA7CiAgY29uc3QgbGV0dGVycyA9IFsiQSIsICJCIiwgIkMiLCAiRCJdOwogIGRvY3VtZW50Lmdl"
    "dEVsZW1lbnRCeUlkKCJxdWVzdGlvbkFyZWEiKS5pbm5lckhUTUwgPSBgCiAgICA8c3BhbiBjbGFzcz0icS1ibG9jay10YWciPiR7"
    "cS5ibG9ja30g4oCiIFNhdm9sICR7dC5pbmRleCArIDF9IC8gJHt0LnF1ZXN0aW9ucy5sZW5ndGh9ICR7dC5tb2RlID09PSAibGVh"
    "ZGVyc2hpcCIgPyAi4oCiIDIuNSBiYWxsIiA6ICIifTwvc3Bhbj4KICAgIDxkaXYgY2xhc3M9InEtdGV4dCI+JHt0LmluZGV4ICsg"
    "MX0uICR7cS50ZXh0fTwvZGl2PgogICAgPGRpdiBjbGFzcz0ib3B0aW9ucyI+JHtxLm9wdGlvbnMubWFwKChvLCBpKSA9PiBgCiAg"
    "ICAgIDxidXR0b24gdHlwZT0iYnV0dG9uIiBjbGFzcz0ib3B0LWJ0biAke3EudXNlcklkeCA9PT0gaSA/ICdzZWxlY3RlZCcgOiAn"
    "J30iIG9uY2xpY2s9InBpY2tPcHQoJHtpfSkiPjxzdHJvbmc+JHtsZXR0ZXJzW2ldfSk8L3N0cm9uZz4gJHtvfTwvYnV0dG9uPgog"
    "ICAgYCkuam9pbigiIil9PC9kaXY+CiAgYDsKICBkb2N1bWVudC5nZXRFbGVtZW50QnlJZCgicHJldkJ0biIpLmRpc2FibGVkID0g"
    "dC5pbmRleCA9PT0gMDsKICBkb2N1bWVudC5nZXRFbGVtZW50QnlJZCgibmV4dEJ0biIpLmRpc2FibGVkID0gdC5pbmRleCA9PT0g"
    "dC5xdWVzdGlvbnMubGVuZ3RoIC0gMTsKICBkb2N1bWVudC5nZXRFbGVtZW50QnlJZCgicGFsZXR0ZSIpLmlubmVySFRNTCA9IHQu"
    "cXVlc3Rpb25zLm1hcCgoeCwgaSkgPT4KICAgIGA8YnV0dG9uIGNsYXNzPSJwLWRvdCAke2kgPT09IHQuaW5kZXggPyAnY3VycmVu"
    "dCcgOiAoeC51c2VySWR4ICE9PSBudWxsID8gJ2Fuc3dlcmVkJyA6ICcnKX0iIG9uY2xpY2s9Imp1bXBRKCR7aX0pIj4ke2kgKyAx"
    "fTwvYnV0dG9uPmAKICApLmpvaW4oIiIpOwp9CgpmdW5jdGlvbiBwaWNrT3B0KGkpIHsgY3VycmVudFRlc3QucXVlc3Rpb25zW2N1"
    "cnJlbnRUZXN0LmluZGV4XS51c2VySWR4ID0gaTsgcmVuZGVyUSgpOyB9CmZ1bmN0aW9uIG5hdlEoZCkgeyBjb25zdCBuID0gY3Vy"
    "cmVudFRlc3QuaW5kZXggKyBkOyBpZiAobiA+PSAwICYmIG4gPCBjdXJyZW50VGVzdC5xdWVzdGlvbnMubGVuZ3RoKSB7IGN1cnJl"
    "bnRUZXN0LmluZGV4ID0gbjsgcmVuZGVyUSgpOyB9IH0KZnVuY3Rpb24ganVtcFEoaSkgeyBjdXJyZW50VGVzdC5pbmRleCA9IGk7"
    "IHJlbmRlclEoKTsgfQpmdW5jdGlvbiBjb25maXJtRmluaXNoKCkgeyBpZiAoY29uZmlybSgiVGVzdG5pIHlha3VubGFiIG5hdGlq"
    "YW5pIGtvJ3Jpc2huaSB4b2hsYXlzaXptaT8iKSkgZmluaXNoVGVzdCgpOyB9CgpmdW5jdGlvbiBmaW5pc2hUZXN0KCkgewogIGNs"
    "ZWFySW50ZXJ2YWwodGltZXJJbnRlcnZhbCk7CiAgY29uc3QgdCA9IGN1cnJlbnRUZXN0OwogIGxldCBjb3JyZWN0ID0gMCwgc2Nv"
    "cmUgPSAwLCBtYXhTY29yZSA9IDA7CiAgY29uc3QgY29tcFN0YXRzID0ge307CiAgdC5xdWVzdGlvbnMuZm9yRWFjaChxID0+IHsK"
    "ICAgIG1heFNjb3JlICs9IHEud2VpZ2h0OwogICAgaWYgKCFjb21wU3RhdHNbcS5ibG9ja10pIGNvbXBTdGF0c1txLmJsb2NrXSA9"
    "IHsgb2s6IDAsIHRvdDogMCB9OwogICAgY29tcFN0YXRzW3EuYmxvY2tdLnRvdCsrOwogICAgaWYgKHEudXNlcklkeCA9PT0gcS5j"
    "b3JyZWN0SWR4KSB7IGNvcnJlY3QrKzsgc2NvcmUgKz0gcS53ZWlnaHQ7IGNvbXBTdGF0c1txLmJsb2NrXS5vaysrOyB9CiAgfSk7"
    "CiAgc2NvcmUgPSBNYXRoLnJvdW5kKHNjb3JlICogMTAwKSAvIDEwMDsKICBtYXhTY29yZSA9IE1hdGgucm91bmQobWF4U2NvcmUg"
    "KiAxMDApIC8gMTAwOwogIGNvbnN0IHBjdCA9IG1heFNjb3JlID4gMCA/IE1hdGgucm91bmQoKHNjb3JlIC8gbWF4U2NvcmUpICog"
    "MTAwMCkgLyAxMCA6IDA7CiAgY29uc3QgZHVyID0gTWF0aC5tYXgoMSwgTWF0aC5yb3VuZCgoRGF0ZS5ub3coKSAtIHQuc3RhcnRl"
    "ZEF0KSAvIDEwMDApKTsKCiAgZmV0Y2goIi9hcGkvc2F2ZS1yZXN1bHQiLCB7CiAgICBtZXRob2Q6ICJQT1NUIiwKICAgIGhlYWRl"
    "cnM6IHsiQ29udGVudC1UeXBlIjogImFwcGxpY2F0aW9uL2pzb24ifSwKICAgIGJvZHk6IEpTT04uc3RyaW5naWZ5KHsKICAgICAg"
    "dXNlcl9pZDogY3VycmVudERpcmVjdG9yLnVzZXJfaWQsCiAgICAgIGZ1bGxfbmFtZTogY3VycmVudERpcmVjdG9yLmZ1bGxfbmFt"
    "ZSwKICAgICAgcm9sZTogImRpcmVrdG9yIiwKICAgICAgc2Nob29sOiBjdXJyZW50RGlyZWN0b3Iuc2Nob29sLAogICAgICBjYXRl"
    "Z29yeTogdC5tb2RlID09PSAibGVhZGVyc2hpcCIgPyAiZGlyZWN0b3JfNDAiIDogImRpcmVjdG9yX3NpdHVhdGlvbnMiLAogICAg"
    "ICBzdWJqZWN0OiAiTWFrdGFiIGJvc2hxYXJ1dmkiLAogICAgICB0aXRsZTogdC50aXRsZSwKICAgICAgY29ycmVjdF9jb3VudDog"
    "Y29ycmVjdCwKICAgICAgdG90YWxfcXVlc3Rpb25zOiB0LnF1ZXN0aW9ucy5sZW5ndGgsCiAgICAgIHNjb3JlLCBtYXhfc2NvcmU6"
    "IG1heFNjb3JlLCBwZXJjZW50OiBwY3QsIGR1cmF0aW9uX3NlYzogZHVyCiAgICB9KQogIH0pLmNhdGNoKCgpID0+IHt9KTsKCiAg"
    "Y29uc3QgY29tcEFyciA9IE9iamVjdC5lbnRyaWVzKGNvbXBTdGF0cykubWFwKChbaywgdl0pID0+ICh7CiAgICBsYWJlbDogaywg"
    "cGN0OiBNYXRoLnJvdW5kKCh2Lm9rIC8gdi50b3QpICogMTAwKSwgb2s6IHYub2ssIHRvdDogdi50b3QKICB9KSkuc29ydCgoYSwg"
    "YikgPT4gYi5wY3QgLSBhLnBjdCk7CgogIGNvbnN0IHN0cm9uZ2VzdCA9IGNvbXBBcnJbMF07CiAgY29uc3Qgd2Vha2VzdCA9IGNv"
    "bXBBcnJbY29tcEFyci5sZW5ndGggLSAxXTsKICBjb25zdCBsZXZlbCA9IHBjdCA+PSA4NSA/ICLwn4yfIFN0cmF0ZWdpayBsaWRl"
    "ciAoQSdsbyBib3NocWFydXYgc2Fsb2hpeWF0aSkiIDoKICAgICAgICAgICAgICAgIHBjdCA+PSA3MCA/ICLinIUgSXNob25jaGxp"
    "IHJhaGJhciAoWXVxb3JpIGRhcmFqYSkiIDoKICAgICAgICAgICAgICAgIHBjdCA+PSA1NSA/ICLimqDvuI8gUml2b2psYW5heW90"
    "Z2FuIHJhaGJhciAoTydydGEgZGFyYWphKSIgOiAi4p2XIEJvc2hxYXJ1diB2YSBtdW9tYWxhIGtvbXBldGVuc2l5YWxhcmluaSBr"
    "dWNoYXl0aXJpc2ggemFydXIiOwoKICBoaWRlQWxsKCk7CiAgY29uc3Qgc3YgPSBkb2N1bWVudC5nZXRFbGVtZW50QnlJZCgic3Vt"
    "bWFyeVZpZXciKTsKICBzdi5jbGFzc0xpc3QucmVtb3ZlKCJoaWRkZW4iKTsKICBzdi5pbm5lckhUTUwgPSBgCiAgICA8aDIgc3R5"
    "bGU9ImNvbG9yOnZhcigtLW5hdnkpO21hcmdpbi1ib3R0b206OHB4OyI+8J+PgSAke3QudGl0bGV9IOKAlCBZYWt1bml5IG5hdGlq"
    "YTwvaDI+CiAgICA8c3BhbiBjbGFzcz0iYmFkZ2UgJHtwY3QgPj0gNzAgPyAnYi1ncmVlbicgOiAocGN0ID49IDU1ID8gJ2ItYW1i"
    "ZXInIDogJ2ItcmVkJyl9IiBzdHlsZT0iZm9udC1zaXplOjEzcHg7cGFkZGluZzo1cHggMTJweDttYXJnaW4tYm90dG9tOjE0cHg7"
    "Ij4ke2xldmVsfTwvc3Bhbj4KICAgIDxkaXYgY2xhc3M9ImtwaS1yb3ciPgogICAgICA8ZGl2IGNsYXNzPSJrcGkiPjxkaXYgY2xh"
    "c3M9ImstbGFiZWwiPlRvJ2cncmkgamF2b2JsYXI8L2Rpdj48ZGl2IGNsYXNzPSJrLXZhbCI+JHtjb3JyZWN0fSAvICR7dC5xdWVz"
    "dGlvbnMubGVuZ3RofTwvZGl2PjwvZGl2PgogICAgICA8ZGl2IGNsYXNzPSJrcGkgZ3JlZW4iPjxkaXYgY2xhc3M9ImstbGFiZWwi"
    "PlRvJ3BsYW5nYW4gYmFsbDwvZGl2PjxkaXYgY2xhc3M9ImstdmFsIj4ke3Njb3JlfSAvICR7bWF4U2NvcmV9PC9kaXY+PC9kaXY+"
    "CiAgICAgIDxkaXYgY2xhc3M9ImtwaSBhbWJlciI+PGRpdiBjbGFzcz0iay1sYWJlbCI+U2Fsb2hpeWF0IGtvJ3JzYXRraWNoaTwv"
    "ZGl2PjxkaXYgY2xhc3M9ImstdmFsIj4ke3BjdH0lPC9kaXY+PC9kaXY+CiAgICAgIDxkaXYgY2xhc3M9ImtwaSI+PGRpdiBjbGFz"
    "cz0iay1sYWJlbCI+U2FyZmxhbmdhbiB2YXF0PC9kaXY+PGRpdiBjbGFzcz0iay12YWwiPiR7TWF0aC5mbG9vcihkdXIvNjApfWQg"
    "JHtkdXIlNjB9czwvZGl2PjwvZGl2PgogICAgPC9kaXY+CiAgICA8ZGl2IGNsYXNzPSJjaGFydC1ib3giIHN0eWxlPSJtYXJnaW4t"
    "dG9wOjEycHg7Ij4KICAgICAgPGgzPllvJ25hbGlzaGxhciBrZXNpbWlkYSBzYWxvaGl5YXQgZGlhZ3JhbW1hc2kgKCUpPC9oMz4K"
    "ICAgICAgPGNhbnZhcyBpZD0iYWlDb21wQ2hhcnQiIHdpZHRoPSI2MDAiIGhlaWdodD0iMjQwIiBzdHlsZT0id2lkdGg6MTAwJTto"
    "ZWlnaHQ6YXV0bzsiPjwvY2FudmFzPgogICAgPC9kaXY+CiAgICA8ZGl2IGNsYXNzPSJhaS1ib3giPgogICAgICA8aDM+8J+kliBB"
    "SSBSYWhiYXIgU2Fsb2hpeWF0aSBUYWhsaWxpPC9oMz4KICAgICAgPHVsPgogICAgICAgIDxsaT48c3Ryb25nPkVuZyBrdWNobGkg"
    "eW8nbmFsaXNoaW5naXo6PC9zdHJvbmc+ICR7c3Ryb25nZXN0LmxhYmVsfSAoJHtzdHJvbmdlc3QucGN0fSUg4oCUICR7c3Ryb25n"
    "ZXN0Lm9rfS8ke3N0cm9uZ2VzdC50b3R9KS48L2xpPgogICAgICAgIDxsaT48c3Ryb25nPlJpdm9qbGFudGlyaXNoIHRhdnNpeWEg"
    "ZXRpbGFkaWdhbiB5byduYWxpc2g6PC9zdHJvbmc+ICR7d2Vha2VzdC5sYWJlbH0gKCR7d2Vha2VzdC5wY3R9JSDigJQgJHt3ZWFr"
    "ZXN0Lm9rfS8ke3dlYWtlc3QudG90fSkuPC9saT4KICAgICAgICA8bGk+PHN0cm9uZz5BbWFsaXkgdGF2c2l5YTo8L3N0cm9uZz4g"
    "JHtwY3QgPj0gODAKICAgICAgICAgID8gIkphbW9hbmdpemRhIG1lbnRvcmxpayB2YSBvY2hpcSBkYXJzIHRhaGxpbGkgdGl6aW1p"
    "bmkgeWFuYWRhIGtlbmdheXRpcmliLCBtYWt0YWIgdGFqcmliYXNpbmkgdHVtYW4gbWlxeW9zaWRhIG9tbWFsYXNodGlyaXNoIHRh"
    "dnNpeWEgZXRpbGFkaS4iCiAgICAgICAgICA6ICJUYSdsaW0gc2lmYXRpbmkgb3NoaXJpc2ggYm8neWljaGEgaGFmdGFsaWsgZGFy"
    "cyBrdXphdHV2aSwgb3RhLW9uYWxhciBiaWxhbiBrb25zdHJ1a3RpdiBtdWxvcW90IHZhIGphbW9hIGljaGlkYSBhZG9sYXRsaSBt"
    "ZXpvbmxpIGJhaG9sYXNoIGFtYWxpeW90aW5pIGt1Y2hheXRpcmluZy4ifTwvbGk+CiAgICAgIDwvdWw+CiAgICA8L2Rpdj4KICAg"
    "IDxkaXYgc3R5bGU9Im1hcmdpbi10b3A6MTZweDtkaXNwbGF5OmZsZXg7Z2FwOjEwcHg7ZmxleC13cmFwOndyYXA7Ij4KICAgICAg"
    "PGJ1dHRvbiBjbGFzcz0iYnRuIGJ0bi1wcmltYXJ5IiBvbmNsaWNrPSJzaG93SG9tZSgpIj7wn4+gIEJvc2ggbWVueXU8L2J1dHRv"
    "bj4KICAgICAgPGJ1dHRvbiBjbGFzcz0iYnRuIGJ0bi1zZWNvbmRhcnkiIG9uY2xpY2s9InN0YXJ0RGlyZWN0b3JUZXN0KCcke3Qu"
    "bW9kZX0nKSI+8J+UhCBZYW5naSB2YXJpYW50ZGEgcWF5dGEgaXNobGFzaDwvYnV0dG9uPgogICAgPC9kaXY+CiAgYDsKICBkcmF3"
    "SEJhckNoYXJ0KCJhaUNvbXBDaGFydCIsIGNvbXBBcnIubWFwKHggPT4gKHsKICAgIGxhYmVsOiB4LmxhYmVsLCB2YWx1ZTogeC5w"
    "Y3QsIGNvbG9yOiB4LnBjdCA+PSA3NSA/ICIjMTU4MDNkIiA6ICh4LnBjdCA+PSA1MCA/ICIjZDk3NzA2IiA6ICIjZGMyNjI2IikK"
    "ICB9KSkpOwp9CgovKiA9PT09PT09PT09PT09PT09PT0gU1RVREVOVCAmIFRFQUNIRVIgQ09NQklORUQgUkVTVUxUUyA9PT09PT09"
    "PT09PT09PT09PT0gKi8KZnVuY3Rpb24gb3BlblNjaG9vbFJlc3VsdHMoKSB7CiAgaGlkZUFsbCgpOwogIGRvY3VtZW50LmdldEVs"
    "ZW1lbnRCeUlkKCJzY2hvb2xSZXN1bHRzVmlldyIpLmNsYXNzTGlzdC5yZW1vdmUoImhpZGRlbiIpOwogIGxvYWRTY2hvb2xSZXN1"
    "bHRzKCk7Cn0KCmZ1bmN0aW9uIGxvYWRTY2hvb2xSZXN1bHRzKCkgewogIGNvbnN0IHNjb3BlID0gZG9jdW1lbnQuZ2V0RWxlbWVu"
    "dEJ5SWQoInJlc1NjaG9vbFNjb3BlIikudmFsdWU7CiAgY29uc3Qgc2Nob29sID0gc2NvcGUgPT09ICJtaW5lIiA/IGN1cnJlbnRE"
    "aXJlY3Rvci5zY2hvb2wgOiAiQmFyY2hhc2kiOwogIGNvbnN0IG5vdGUgPSBkb2N1bWVudC5nZXRFbGVtZW50QnlJZCgicmVzU3Rh"
    "dHVzTm90ZSIpOwogIG5vdGUudGV4dENvbnRlbnQgPSAiTmF0aWphbGFyIHl1a2xhbm1vcWRhLi4uIjsKCiAgZmV0Y2goYC9hcGkv"
    "cmVzdWx0cz9zY2hvb2w9JHtlbmNvZGVVUklDb21wb25lbnQoc2Nob29sKX1gKQogICAgLnRoZW4ociA9PiB7IGlmICghci5vaykg"
    "dGhyb3cgbmV3IEVycm9yKCk7IHJldHVybiByLmpzb24oKTsgfSkKICAgIC50aGVuKGQgPT4gewogICAgICBjb21iaW5lZERhdGEg"
    "PSBkLmFsbCB8fCBbXTsKICAgICAgbm90ZS50ZXh0Q29udGVudCA9IGBKb25saSBiYXphOiAke3NjaG9vbH0g4oCUIGphbWkgJHtj"
    "b21iaW5lZERhdGEubGVuZ3RofSB0YSBuYXRpamEgKCR7KGQuc3R1ZGVudHN8fFtdKS5sZW5ndGh9IG8ncXV2Y2hpLCAkeyhkLnRl"
    "YWNoZXJzfHxbXSkubGVuZ3RofSBvJ3FpdHV2Y2hpKS5gOwogICAgICByZW5kZXJDb21iaW5lZFRhYmxlKCk7CiAgICAgIHJlbmRl"
    "ckNvbWJpbmVkQ2hhcnRzKCk7CiAgICB9KQogICAgLmNhdGNoKCgpID0+IHsKICAgICAgLy8gRmFsbGJhY2s6IHNob3cgbG9jYWwg"
    "dGVhY2hlciByZXN1bHRzIGlmIGF2YWlsYWJsZSBvZmZsaW5lCiAgICAgIGNvbnN0IGxvY2FsVGVhID0gSlNPTi5wYXJzZShsb2Nh"
    "bFN0b3JhZ2UuZ2V0SXRlbSgia2FybWFuYV90ZWFjaGVyX2hpc3RvcnkiKSB8fCAiW10iKS5tYXAoeCA9PiAoey4uLngsIHJvbGU6"
    "ICJvcWl0dXZjaGkifSkpOwogICAgICBjb21iaW5lZERhdGEgPSBzY2hvb2wgPT09ICJCYXJjaGFzaSIgPyBsb2NhbFRlYSA6IGxv"
    "Y2FsVGVhLmZpbHRlcih4ID0+IHguc2Nob29sID09PSBzY2hvb2wpOwogICAgICBub3RlLnRleHRDb250ZW50ID0gYE9mbGF5biBy"
    "ZWppbSAoYm90IHNlcnZlcmlnYSB1bGFubWFkaSk6IGxva2FsIHNhcWxhbmdhbiAke2NvbWJpbmVkRGF0YS5sZW5ndGh9IHRhIG5h"
    "dGlqYSBrbydyc2F0aWxtb3FkYS5gOwogICAgICByZW5kZXJDb21iaW5lZFRhYmxlKCk7CiAgICAgIHJlbmRlckNvbWJpbmVkQ2hh"
    "cnRzKCk7CiAgICB9KTsKfQoKZnVuY3Rpb24gc2V0UmVzUm9sZShyb2xlKSB7CiAgcmVzUm9sZUZpbHRlciA9IHJvbGU7CiAgZG9j"
    "dW1lbnQuZ2V0RWxlbWVudEJ5SWQoInJ0QWxsIikuY2xhc3NMaXN0LnRvZ2dsZSgiYWN0aXZlIiwgcm9sZSA9PT0gImFsbCIpOwog"
    "IGRvY3VtZW50LmdldEVsZW1lbnRCeUlkKCJydFN0dSIpLmNsYXNzTGlzdC50b2dnbGUoImFjdGl2ZSIsIHJvbGUgPT09ICJvcXV2"
    "Y2hpIik7CiAgZG9jdW1lbnQuZ2V0RWxlbWVudEJ5SWQoInJ0VGVhIikuY2xhc3NMaXN0LnRvZ2dsZSgiYWN0aXZlIiwgcm9sZSA9"
    "PT0gIm9xaXR1dmNoaSIpOwogIHJlbmRlckNvbWJpbmVkVGFibGUoKTsKfQoKZnVuY3Rpb24gcmVuZGVyQ29tYmluZWRUYWJsZSgp"
    "IHsKICBjb25zdCBxID0gKGRvY3VtZW50LmdldEVsZW1lbnRCeUlkKCJyZXNTZWFyY2giKS52YWx1ZSB8fCAiIikudG9Mb3dlckNh"
    "c2UoKTsKICBjb25zdCByb3dzID0gY29tYmluZWREYXRhLmZpbHRlcihyID0+CiAgICAocmVzUm9sZUZpbHRlciA9PT0gImFsbCIg"
    "fHwgci5yb2xlID09PSByZXNSb2xlRmlsdGVyKSAmJgogICAgKCFxIHx8IGAke3IuZnVsbF9uYW1lfSAke3Iuc3ViamVjdH0gJHty"
    "LnNjaG9vbH1gLnRvTG93ZXJDYXNlKCkuaW5jbHVkZXMocSkpCiAgKTsKICBjb25zdCBzdHVDbnQgPSBjb21iaW5lZERhdGEuZmls"
    "dGVyKHIgPT4gci5yb2xlID09PSAib3F1dmNoaSIpLmxlbmd0aDsKICBjb25zdCB0ZWFDbnQgPSBjb21iaW5lZERhdGEuZmlsdGVy"
    "KHIgPT4gci5yb2xlID09PSAib3FpdHV2Y2hpIikubGVuZ3RoOwogIGNvbnN0IGF2Z1BjdCA9IGNvbWJpbmVkRGF0YS5sZW5ndGgg"
    "PyBNYXRoLnJvdW5kKGNvbWJpbmVkRGF0YS5yZWR1Y2UoKHMsIHgpID0+IHMgKyBOdW1iZXIoeC5wZXJjZW50IHx8IDApLCAwKSAv"
    "IGNvbWJpbmVkRGF0YS5sZW5ndGggKiAxMCkgLyAxMCA6IDA7CgogIGRvY3VtZW50LmdldEVsZW1lbnRCeUlkKCJjb21iaW5lZEtw"
    "aXMiKS5pbm5lckhUTUwgPSBgCiAgICA8ZGl2IGNsYXNzPSJrcGkiPjxkaXYgY2xhc3M9ImstbGFiZWwiPkphbWkgdGVzdGxhcjwv"
    "ZGl2PjxkaXYgY2xhc3M9ImstdmFsIj4ke2NvbWJpbmVkRGF0YS5sZW5ndGh9PC9kaXY+PC9kaXY+CiAgICA8ZGl2IGNsYXNzPSJr"
    "cGkiPjxkaXYgY2xhc3M9ImstbGFiZWwiPk8ncXV2Y2hpbGFyIChCb3QpPC9kaXY+PGRpdiBjbGFzcz0iay12YWwiPiR7c3R1Q250"
    "fTwvZGl2PjwvZGl2PgogICAgPGRpdiBjbGFzcz0ia3BpIGdyZWVuIj48ZGl2IGNsYXNzPSJrLWxhYmVsIj5PJ3FpdHV2Y2hpbGFy"
    "IChXZWIpPC9kaXY+PGRpdiBjbGFzcz0iay12YWwiPiR7dGVhQ250fTwvZGl2PjwvZGl2PgogICAgPGRpdiBjbGFzcz0ia3BpIGFt"
    "YmVyIj48ZGl2IGNsYXNzPSJrLWxhYmVsIj5PJ3J0YWNoYSBmb2l6PC9kaXY+PGRpdiBjbGFzcz0iay12YWwiPiR7YXZnUGN0fSU8"
    "L2Rpdj48L2Rpdj4KICBgOwoKICBjb25zdCB0Ym9keSA9IGRvY3VtZW50LnF1ZXJ5U2VsZWN0b3IoIiNjb21iaW5lZFRhYmxlIHRi"
    "b2R5Iik7CiAgaWYgKCFyb3dzLmxlbmd0aCkgewogICAgdGJvZHkuaW5uZXJIVE1MID0gYDx0cj48dGQgY29sc3Bhbj0iOSIgc3R5"
    "bGU9InRleHQtYWxpZ246Y2VudGVyO2NvbG9yOnZhcigtLW11dGVkKTtwYWRkaW5nOjE4cHg7Ij5Ib3ppcmNoYSBidSBmaWx0ciBi"
    "byd5aWNoYSB0ZXN0IG5hdGlqYWxhcmkgdG9waWxtYWRpLjwvdGQ+PC90cj5gOwogICAgcmV0dXJuOwogIH0KICB0Ym9keS5pbm5l"
    "ckhUTUwgPSByb3dzLm1hcChyID0+IGAKICAgIDx0cj4KICAgICAgPHRkPjxzdHJvbmc+JHtyLmZ1bGxfbmFtZX08L3N0cm9uZz48"
    "L3RkPgogICAgICA8dGQ+PHNwYW4gY2xhc3M9ImJhZGdlICR7ci5yb2xlID09PSAnb3FpdHV2Y2hpJyA/ICdiLWdyZWVuJyA6IChy"
    "LnJvbGUgPT09ICdvcXV2Y2hpJyA/ICdiLWJsdWUnIDogJ2ItYW1iZXInKX0iPiR7ci5yb2xlfTwvc3Bhbj48L3RkPgogICAgICA8"
    "dGQ+JHtyLnNjaG9vbH08L3RkPgogICAgICA8dGQ+JHtyLnN1YmplY3R9PC90ZD4KICAgICAgPHRkPiR7ci5jYXRlZ29yeX08L3Rk"
    "PgogICAgICA8dGQ+JHtyLmNvcnJlY3RfY291bnR9LyR7ci50b3RhbF9xdWVzdGlvbnN9PC90ZD4KICAgICAgPHRkPjxzdHJvbmc+"
    "JHtyLnNjb3JlfTwvc3Ryb25nPi8ke3IubWF4X3Njb3JlfTwvdGQ+CiAgICAgIDx0ZD4ke3IucGVyY2VudH0lPC90ZD4KICAgICAg"
    "PHRkPiR7KHIuY3JlYXRlZF9hdCB8fCAiIikuc2xpY2UoMCwgMTYpfTwvdGQ+CiAgICA8L3RyPgogIGApLmpvaW4oIiIpOwp9Cgpm"
    "dW5jdGlvbiByZW5kZXJDb21iaW5lZENoYXJ0cygpIHsKICBjb25zdCBhdmdGb3IgPSByb2xlID0+IHsKICAgIGNvbnN0IGFyciA9"
    "IGNvbWJpbmVkRGF0YS5maWx0ZXIoeCA9PiB4LnJvbGUgPT09IHJvbGUpOwogICAgaWYgKCFhcnIubGVuZ3RoKSByZXR1cm4gMDsK"
    "ICAgIHJldHVybiBNYXRoLnJvdW5kKGFyci5yZWR1Y2UoKHMsIHgpID0+IHMgKyBOdW1iZXIoeC5wZXJjZW50IHx8IDApLCAwKSAv"
    "IGFyci5sZW5ndGgpOwogIH07CiAgZHJhd0JhckNoYXJ0KCJyb2xlQXZnQ2hhcnQiLCBbCiAgICB7IGxhYmVsOiAiTydxdXZjaGls"
    "YXIiLCB2YWx1ZTogYXZnRm9yKCJvcXV2Y2hpIiksIGNvbG9yOiAiIzFkNGVkOCIgfSwKICAgIHsgbGFiZWw6ICJPJ3FpdHV2Y2hp"
    "bGFyIiwgdmFsdWU6IGF2Z0Zvcigib3FpdHV2Y2hpIiksIGNvbG9yOiAiIzE1ODAzZCIgfSwKICAgIHsgbGFiZWw6ICJEaXJla3Rv"
    "cmxhciIsIHZhbHVlOiBhdmdGb3IoImRpcmVrdG9yIiksIGNvbG9yOiAiIzBmNzY2ZSIgfQogIF0pOwogIGNvbnN0IGhpID0gY29t"
    "YmluZWREYXRhLmZpbHRlcih4ID0+IHgucGVyY2VudCA+PSA4MCkubGVuZ3RoOwogIGNvbnN0IG1pZCA9IGNvbWJpbmVkRGF0YS5m"
    "aWx0ZXIoeCA9PiB4LnBlcmNlbnQgPj0gNjAgJiYgeC5wZXJjZW50IDwgODApLmxlbmd0aDsKICBjb25zdCBsbyA9IGNvbWJpbmVk"
    "RGF0YS5maWx0ZXIoeCA9PiB4LnBlcmNlbnQgPCA2MCkubGVuZ3RoOwogIGRyYXdCYXJDaGFydCgicmVzRGlzdENoYXJ0IiwgWwog"
    "ICAgeyBsYWJlbDogIjgwJSsgKEEnbG8pIiwgdmFsdWU6IGhpLCBjb2xvcjogIiMxNTgwM2QiIH0sCiAgICB7IGxhYmVsOiAiNjDi"
    "gJM3OSUiLCB2YWx1ZTogbWlkLCBjb2xvcjogIiNkOTc3MDYiIH0sCiAgICB7IGxhYmVsOiAiPDYwJSIsIHZhbHVlOiBsbywgY29s"
    "b3I6ICIjZGMyNjI2IiB9CiAgXSk7Cn0KCi8qID09PT09PT09PT09PT09PT09PSAyMDI2IEFUVEVTVEFUSU9OID09PT09PT09PT09"
    "PT09PT09PSAqLwpmdW5jdGlvbiBvcGVuUmVzdWx0czIwMjYoKSB7CiAgaGlkZUFsbCgpOwogIGRvY3VtZW50LmdldEVsZW1lbnRC"
    "eUlkKCJyZXN1bHRzMjAyNlZpZXciKS5jbGFzc0xpc3QucmVtb3ZlKCJoaWRkZW4iKTsKICBkb2N1bWVudC5nZXRFbGVtZW50QnlJ"
    "ZCgib3JkZXJSZWZUZXh0IikudGV4dENvbnRlbnQgPSBBVFRfREFUQS5vcmRlcl9yZWY7CiAgY29uc3Qgc2YgPSBkb2N1bWVudC5n"
    "ZXRFbGVtZW50QnlJZCgiaGlnaFN1YmpGaWx0ZXIiKTsKICBpZiAoc2Yub3B0aW9ucy5sZW5ndGggPD0gMSkgewogICAgWy4uLm5l"
    "dyBTZXQoQVRUX0RBVEEuaGlnaF9zY29yZXJzLm1hcCh4ID0+IHguc3ViamVjdCkpXS5zb3J0KCkuZm9yRWFjaChzID0+IHNmLmlu"
    "bmVySFRNTCArPSBgPG9wdGlvbiB2YWx1ZT0iJHtzfSI+JHtzfTwvb3B0aW9uPmApOwogIH0KICByZW5kZXJTcHJpbmcyMDI2KCk7"
    "CiAgcmVuZGVyU3ByaW5nVGFibGUoKTsKICByZW5kZXJIaWdoQ2hhcnRzKCk7CiAgcmVuZGVySGlnaFRhYmxlKCk7Cn0KCmZ1bmN0"
    "aW9uIHN3aXRjaDIwMjZUYWIodGFiKSB7CiAgZG9jdW1lbnQuZ2V0RWxlbWVudEJ5SWQoInRhYlNwcmluZyIpLmNsYXNzTGlzdC50"
    "b2dnbGUoImFjdGl2ZSIsIHRhYiA9PT0gInNwcmluZyIpOwogIGRvY3VtZW50LmdldEVsZW1lbnRCeUlkKCJ0YWJIaWdoIikuY2xh"
    "c3NMaXN0LnRvZ2dsZSgiYWN0aXZlIiwgdGFiID09PSAiaGlnaCIpOwogIGRvY3VtZW50LmdldEVsZW1lbnRCeUlkKCJzcHJpbmdQ"
    "YW5lbCIpLmNsYXNzTGlzdC50b2dnbGUoImhpZGRlbiIsIHRhYiAhPT0gInNwcmluZyIpOwogIGRvY3VtZW50LmdldEVsZW1lbnRC"
    "eUlkKCJoaWdoUGFuZWwiKS5jbGFzc0xpc3QudG9nZ2xlKCJoaWRkZW4iLCB0YWIgIT09ICJoaWdoIik7CiAgaWYgKHRhYiA9PT0g"
    "InNwcmluZyIpIHJlbmRlclNwcmluZzIwMjYoKTsKICBlbHNlIHJlbmRlckhpZ2hDaGFydHMoKTsKfQoKZnVuY3Rpb24gcmVuZGVy"
    "U3ByaW5nMjAyNigpIHsKICBjb25zdCB0ID0gQVRUX0RBVEEudG90YWxzOwogIGRvY3VtZW50LmdldEVsZW1lbnRCeUlkKCJzcHJp"
    "bmdLcGlzIikuaW5uZXJIVE1MID0gYAogICAgPGRpdiBjbGFzcz0ia3BpIj48ZGl2IGNsYXNzPSJrLWxhYmVsIj5KYW1pIGlzaHRp"
    "cm9rY2hpbGFyPC9kaXY+PGRpdiBjbGFzcz0iay12YWwiPiR7dC5wYXJ0aWNpcGFudHN9PC9kaXY+PC9kaXY+CiAgICA8ZGl2IGNs"
    "YXNzPSJrcGkgZ3JlZW4iPjxkaXYgY2xhc3M9ImstbGFiZWwiPk9saXkgdG9pZmE8L2Rpdj48ZGl2IGNsYXNzPSJrLXZhbCI+JHt0"
    "Lm9saXl9PC9kaXY+PC9kaXY+CiAgICA8ZGl2IGNsYXNzPSJrcGkiPjxkaXYgY2xhc3M9ImstbGFiZWwiPjEtdG9pZmE8L2Rpdj48"
    "ZGl2IGNsYXNzPSJrLXZhbCI+JHt0LmJpcmluY2hpfTwvZGl2PjwvZGl2PgogICAgPGRpdiBjbGFzcz0ia3BpIGFtYmVyIj48ZGl2"
    "IGNsYXNzPSJrLWxhYmVsIj4yLXRvaWZhPC9kaXY+PGRpdiBjbGFzcz0iay12YWwiPiR7dC5pa2tpbmNoaX08L2Rpdj48L2Rpdj4K"
    "ICAgIDxkaXYgY2xhc3M9ImtwaSByZWQiPjxkaXYgY2xhc3M9ImstbGFiZWwiPk8ndGEgb2xtYWdhbjwvZGl2PjxkaXYgY2xhc3M9"
    "ImstdmFsIj4ke3QuZXh0cmFfZmFpbGVkfTwvZGl2PjwvZGl2PgogICAgPGRpdiBjbGFzcz0ia3BpIGdyZWVuIj48ZGl2IGNsYXNz"
    "PSJrLWxhYmVsIj44NisgYmFsbCAoMTEtaWxvdmEpPC9kaXY+PGRpdiBjbGFzcz0iay12YWwiPiR7QVRUX0RBVEEuaGlnaF9zY29y"
    "ZXJzLmxlbmd0aH08L2Rpdj48L2Rpdj4KICBgOwogIGRyYXdEb251dENoYXJ0KCJkb251dENoYXJ0IiwgWwogICAgeyBsYWJlbDog"
    "Ik9saXkgdG9pZmEiLCB2YWx1ZTogdC5vbGl5LCBjb2xvcjogIiMxNTgwM2QiIH0sCiAgICB7IGxhYmVsOiAiMS10b2lmYSIsIHZh"
    "bHVlOiB0LmJpcmluY2hpLCBjb2xvcjogIiMxZDRlZDgiIH0sCiAgICB7IGxhYmVsOiAiMi10b2lmYSIsIHZhbHVlOiB0Lmlra2lu"
    "Y2hpLCBjb2xvcjogIiNkOTc3MDYiIH0sCiAgICB7IGxhYmVsOiAiTyd0YSBvbG1hZ2FuIiwgdmFsdWU6IHQuZXh0cmFfZmFpbGVk"
    "LCBjb2xvcjogIiNkYzI2MjYiIH0sCiAgICB7IGxhYmVsOiAiTXV0YXhhc3NpcyBzYXFsLiIsIHZhbHVlOiB0Lm11dGF4YXNzaXMs"
    "IGNvbG9yOiAiIzY0NzQ4YiIgfQogIF0pOwogIGNvbnN0IHRvcDEwID0gQVRUX0RBVEEuc2Nob29scy5zbGljZSgpLnNvcnQoKGEs"
    "IGIpID0+IChiLm9saXkgKyBiLmJpcmluY2hpKSAtIChhLm9saXkgKyBhLmJpcmluY2hpKSkuc2xpY2UoMCwgMTApOwogIGRyYXdC"
    "YXJDaGFydCgidG9wU2Nob29sc0NoYXJ0IiwgdG9wMTAubWFwKHMgPT4gKHsgbGFiZWw6IHMuc2Nob29sLnJlcGxhY2UoIi1tYWt0"
    "YWIiLCAiIiksIHZhbHVlOiBzLm9saXkgKyBzLmJpcmluY2hpLCBjb2xvcjogIiMwYzJkNTciIH0pKSk7Cn0KCmZ1bmN0aW9uIHJl"
    "bmRlclNwcmluZ1RhYmxlKCkgewogIGNvbnN0IHEgPSAoZG9jdW1lbnQuZ2V0RWxlbWVudEJ5SWQoInNwcmluZ1NlYXJjaCIpLnZh"
    "bHVlIHx8ICIiKS50b0xvd2VyQ2FzZSgpOwogIGNvbnN0IG15TnVtID0gY3VycmVudERpcmVjdG9yID8gcGFyc2VJbnQoY3VycmVu"
    "dERpcmVjdG9yLnNjaG9vbCwgMTApIDogLTE7CiAgZG9jdW1lbnQucXVlcnlTZWxlY3RvcigiI3NwcmluZ1RhYmxlIHRib2R5Iiku"
    "aW5uZXJIVE1MID0gQVRUX0RBVEEuc2Nob29scwogICAgLmZpbHRlcihzID0+ICFxIHx8IHMuc2Nob29sLnRvTG93ZXJDYXNlKCku"
    "aW5jbHVkZXMocSkgfHwgU3RyaW5nKHMubnVtKSA9PT0gcSkKICAgIC5tYXAocyA9PiBgCiAgICAgIDx0ciBjbGFzcz0iJHtzLm51"
    "bSA9PT0gbXlOdW0gPyAnaGlnaGxpZ2h0LXNjaG9vbCcgOiAnJ30iPgogICAgICAgIDx0ZD4ke3MubnVtfTwvdGQ+PHRkPjxzdHJv"
    "bmc+JHtzLnNjaG9vbH08L3N0cm9uZz48L3RkPjx0ZD4ke3MucGFydGljaXBhbnRzfTwvdGQ+CiAgICAgICAgPHRkPiR7cy5tYW5k"
    "YXRvcnl9PC90ZD48dGQ+JHtzLmV4dHJhb3JkaW5hcnl9PC90ZD48dGQ+PHNwYW4gY2xhc3M9ImJhZGdlIGItcmVkIj4ke3MuZXh0"
    "cmFfZmFpbGVkfTwvc3Bhbj48L3RkPgogICAgICAgIDx0ZD48c3BhbiBjbGFzcz0iYmFkZ2UgYi1ncmVlbiI+JHtzLm9saXl9PC9z"
    "cGFuPjwvdGQ+PHRkPjxzcGFuIGNsYXNzPSJiYWRnZSBiLWJsdWUiPiR7cy5iaXJpbmNoaX08L3NwYW4+PC90ZD4KICAgICAgICA8"
    "dGQ+PHNwYW4gY2xhc3M9ImJhZGdlIGItYW1iZXIiPiR7cy5pa2tpbmNoaX08L3NwYW4+PC90ZD48dGQ+JHtzLm11dGF4YXNzaXN9"
    "PC90ZD4KICAgICAgICA8dGQ+JHtzLm5vdF9maXR9PC90ZD48dGQ+JHtzLm5vX2RlZ3JlZV9ub3RfZml0fTwvdGQ+PHRkPiR7cy5l"
    "eGN1c2VkX2Fic2VudH08L3RkPgogICAgICA8L3RyPgogICAgYCkuam9pbigiIik7Cn0KCmZ1bmN0aW9uIHJlbmRlckhpZ2hDaGFy"
    "dHMoKSB7CiAgY29uc3QgYnlTdWJqID0ge30sIGJ5U2NvcmUgPSB7fTsKICBBVFRfREFUQS5oaWdoX3Njb3JlcnMuZm9yRWFjaCh4"
    "ID0+IHsKICAgIGNvbnN0IHMgPSB4LnN1YmplY3Quc3BsaXQoIiAoIilbMF07CiAgICBieVN1Ympbc10gPSAoYnlTdWJqW3NdIHx8"
    "IDApICsgMTsKICAgIGJ5U2NvcmVbeC5zY29yZV0gPSAoYnlTY29yZVt4LnNjb3JlXSB8fCAwKSArIDE7CiAgfSk7CiAgZHJhd0Jh"
    "ckNoYXJ0KCJoaWdoU3ViakNoYXJ0IiwgT2JqZWN0LmVudHJpZXMoYnlTdWJqKS5zb3J0KChhLGIpID0+IGJbMV0tYVsxXSkuc2xp"
    "Y2UoMCw4KS5tYXAoKFtsLHZdKSA9PiAoewogICAgbGFiZWw6IGwubGVuZ3RoID4gMTEgPyBsLnNsaWNlKDAsMTEpKyLigKYiIDog"
    "bCwgdmFsdWU6IHYsIGNvbG9yOiAiIzFiNGY4YyIKICB9KSkpOwogIGRyYXdCYXJDaGFydCgiaGlnaFNjb3JlQ2hhcnQiLCBPYmpl"
    "Y3QuZW50cmllcyhieVNjb3JlKS5zb3J0KChhLGIpID0+IE51bWJlcihhWzBdKS1OdW1iZXIoYlswXSkpLm1hcCgoW2wsdl0pID0+"
    "ICh7CiAgICBsYWJlbDogbCsiIGIiLCB2YWx1ZTogdiwgY29sb3I6ICIjMTU4MDNkIgogIH0pKSk7Cn0KCmZ1bmN0aW9uIHJlbmRl"
    "ckhpZ2hUYWJsZSgpIHsKICBjb25zdCBxID0gKGRvY3VtZW50LmdldEVsZW1lbnRCeUlkKCJoaWdoU2VhcmNoIikudmFsdWUgfHwg"
    "IiIpLnRvTG93ZXJDYXNlKCk7CiAgY29uc3Qgc2YgPSBkb2N1bWVudC5nZXRFbGVtZW50QnlJZCgiaGlnaFN1YmpGaWx0ZXIiKS52"
    "YWx1ZTsKICBkb2N1bWVudC5xdWVyeVNlbGVjdG9yKCIjaGlnaFRhYmxlIHRib2R5IikuaW5uZXJIVE1MID0gQVRUX0RBVEEuaGln"
    "aF9zY29yZXJzCiAgICAuZmlsdGVyKHggPT4gKCFzZiB8fCB4LnN1YmplY3QgPT09IHNmKSAmJiAoIXEgfHwgYCR7eC5mdWxsX25h"
    "bWV9ICR7eC5zY2hvb2x9ICR7eC5zdWJqZWN0fWAudG9Mb3dlckNhc2UoKS5pbmNsdWRlcyhxKSkpCiAgICAubWFwKHggPT4gYAog"
    "ICAgICA8dHI+CiAgICAgICAgPHRkPiR7eC5udW19PC90ZD48dGQ+PHN0cm9uZz4ke3guZnVsbF9uYW1lfTwvc3Ryb25nPjwvdGQ+"
    "PHRkPiR7eC5zY2hvb2x9PC90ZD4KICAgICAgICA8dGQ+JHt4LnN1YmplY3R9PC90ZD48dGQ+PHNwYW4gY2xhc3M9ImJhZGdlIGIt"
    "Z3JlZW4iPiR7eC5zY29yZX0gYmFsbDwvc3Bhbj48L3RkPgogICAgICAgIDx0ZD4ke3guY2F0ZWdvcnl9PC90ZD48dGQ+JHt4LmNl"
    "cnRfc2VyaWVzfSAke3guY2VydF9udW1iZXJ9PC90ZD48dGQ+JHt4LnllYXJ9ICR7eC5wZXJpb2R9PC90ZD4KICAgICAgPC90cj4K"
    "ICAgIGApLmpvaW4oIiIpOwp9CgpmdW5jdGlvbiBkcmF3RG9udXRDaGFydChpZCwgaXRlbXMpIHsKICBjb25zdCBjID0gZG9jdW1l"
    "bnQuZ2V0RWxlbWVudEJ5SWQoaWQpOyBpZiAoIWMpIHJldHVybjsKICBjb25zdCBjdHggPSBjLmdldENvbnRleHQoIjJkIik7IGN0"
    "eC5jbGVhclJlY3QoMCwgMCwgYy53aWR0aCwgYy5oZWlnaHQpOwogIGNvbnN0IHRvdGFsID0gaXRlbXMucmVkdWNlKChzLCB4KSA9"
    "PiBzICsgeC52YWx1ZSwgMCkgfHwgMTsKICBsZXQgYW5nbGUgPSAtTWF0aC5QSSAvIDI7CiAgaXRlbXMuZm9yRWFjaChpdCA9PiB7"
    "CiAgICBjb25zdCBzbCA9IChpdC52YWx1ZSAvIHRvdGFsKSAqIE1hdGguUEkgKiAyOwogICAgY3R4LmJlZ2luUGF0aCgpOyBjdHgu"
    "bW92ZVRvKDEyMCwgMTMwKTsgY3R4LmFyYygxMjAsIDEzMCwgODgsIGFuZ2xlLCBhbmdsZSArIHNsKTsgY3R4LmNsb3NlUGF0aCgp"
    "OwogICAgY3R4LmZpbGxTdHlsZSA9IGl0LmNvbG9yOyBjdHguZmlsbCgpOyBhbmdsZSArPSBzbDsKICB9KTsKICBjdHguYmVnaW5Q"
    "YXRoKCk7IGN0eC5hcmMoMTIwLCAxMzAsIDQ2LCAwLCBNYXRoLlBJICogMik7IGN0eC5maWxsU3R5bGUgPSAiI2ZmZiI7IGN0eC5m"
    "aWxsKCk7CiAgY3R4LmZpbGxTdHlsZSA9ICIjMGMyZDU3IjsgY3R4LmZvbnQgPSAiYm9sZCAxOHB4IHNhbnMtc2VyaWYiOyBjdHgu"
    "dGV4dEFsaWduID0gImNlbnRlciI7CiAgY3R4LmZpbGxUZXh0KFN0cmluZyh0b3RhbCksIDEyMCwgMTM0KTsKICBjdHguZmlsbFN0"
    "eWxlID0gIiM0NzU1NjkiOyBjdHguZm9udCA9ICIxMXB4IHNhbnMtc2VyaWYiOyBjdHguZmlsbFRleHQoImphbWkiLCAxMjAsIDE0"
    "OSk7CiAgY3R4LnRleHRBbGlnbiA9ICJsZWZ0IjsKICBpdGVtcy5mb3JFYWNoKChpdCwgaSkgPT4gewogICAgY29uc3QgeSA9IDQ4"
    "ICsgaSAqIDM2OwogICAgY3R4LmZpbGxTdHlsZSA9IGl0LmNvbG9yOyBjdHguZmlsbFJlY3QoMjM2LCB5LCAxNCwgMTQpOwogICAg"
    "Y3R4LmZpbGxTdHlsZSA9ICIjMGYxNzJhIjsgY3R4LmZvbnQgPSAiYm9sZCAxMnB4IHNhbnMtc2VyaWYiOyBjdHguZmlsbFRleHQo"
    "aXQubGFiZWwsIDI1OCwgeSArIDExKTsKICAgIGN0eC5maWxsU3R5bGUgPSAiIzQ3NTU2OSI7IGN0eC5mb250ID0gIjExLjVweCBz"
    "YW5zLXNlcmlmIjsgY3R4LmZpbGxUZXh0KGAke2l0LnZhbHVlfSAoJHtNYXRoLnJvdW5kKGl0LnZhbHVlKjEwMC90b3RhbCl9JSlg"
    "LCAyNTgsIHkgKyAyNSk7CiAgfSk7Cn0KCmZ1bmN0aW9uIGRyYXdCYXJDaGFydChpZCwgaXRlbXMpIHsKICBjb25zdCBjID0gZG9j"
    "dW1lbnQuZ2V0RWxlbWVudEJ5SWQoaWQpOyBpZiAoIWMpIHJldHVybjsKICBjb25zdCBjdHggPSBjLmdldENvbnRleHQoIjJkIik7"
    "IGN0eC5jbGVhclJlY3QoMCwgMCwgYy53aWR0aCwgYy5oZWlnaHQpOwogIGlmICghaXRlbXMubGVuZ3RoKSByZXR1cm47CiAgY29u"
    "c3QgbWF4ViA9IE1hdGgubWF4KC4uLml0ZW1zLm1hcCh4ID0+IHgudmFsdWUpLCAxKTsKICBjb25zdCBwYWRMID0gMzQsIHBhZEIg"
    "PSA0NiwgcGFkVCA9IDI0LCBwYWRSID0gMTQ7CiAgY29uc3QgdyA9IGMud2lkdGggLSBwYWRMIC0gcGFkUiwgaCA9IGMuaGVpZ2h0"
    "IC0gcGFkVCAtIHBhZEI7CiAgY29uc3QgYncgPSBNYXRoLm1pbigzOCwgKHcgLyBpdGVtcy5sZW5ndGgpICogMC42NSksIGdhcCA9"
    "IHcgLyBpdGVtcy5sZW5ndGg7CiAgY3R4LnN0cm9rZVN0eWxlID0gIiNlMmU4ZjAiOyBjdHguYmVnaW5QYXRoKCk7IGN0eC5tb3Zl"
    "VG8ocGFkTCwgcGFkVCArIGgpOyBjdHgubGluZVRvKHBhZEwgKyB3LCBwYWRUICsgaCk7IGN0eC5zdHJva2UoKTsKICBpdGVtcy5m"
    "b3JFYWNoKChpdCwgaSkgPT4gewogICAgY29uc3QgYmggPSAoaXQudmFsdWUgLyBtYXhWKSAqIGg7CiAgICBjb25zdCB4ID0gcGFk"
    "TCArIGkgKiBnYXAgKyAoZ2FwIC0gYncpIC8gMiwgeSA9IHBhZFQgKyBoIC0gYmg7CiAgICBjdHguZmlsbFN0eWxlID0gaXQuY29s"
    "b3I7IGN0eC5maWxsUmVjdCh4LCB5LCBidywgYmgpOwogICAgY3R4LmZpbGxTdHlsZSA9ICIjMGYxNzJhIjsgY3R4LmZvbnQgPSAi"
    "Ym9sZCAxMXB4IHNhbnMtc2VyaWYiOyBjdHgudGV4dEFsaWduID0gImNlbnRlciI7CiAgICBjdHguZmlsbFRleHQoU3RyaW5nKGl0"
    "LnZhbHVlKSwgeCArIGJ3IC8gMiwgeSAtIDUpOwogICAgY3R4LnNhdmUoKTsgY3R4LnRyYW5zbGF0ZSh4ICsgYncgLyAyLCBwYWRU"
    "ICsgaCArIDE0KTsgY3R4LnJvdGF0ZShpdGVtcy5sZW5ndGggPiA2ID8gLTAuMzUgOiAwKTsKICAgIGN0eC5maWxsU3R5bGUgPSAi"
    "IzQ3NTU2OSI7IGN0eC5mb250ID0gIjEwLjVweCBzYW5zLXNlcmlmIjsgY3R4LmZpbGxUZXh0KGl0LmxhYmVsLCAwLCAwKTsgY3R4"
    "LnJlc3RvcmUoKTsKICB9KTsKfQoKZnVuY3Rpb24gZHJhd0hCYXJDaGFydChpZCwgaXRlbXMpIHsKICBjb25zdCBjID0gZG9jdW1l"
    "bnQuZ2V0RWxlbWVudEJ5SWQoaWQpOyBpZiAoIWMpIHJldHVybjsKICBjb25zdCBjdHggPSBjLmdldENvbnRleHQoIjJkIik7IGN0"
    "eC5jbGVhclJlY3QoMCwgMCwgYy53aWR0aCwgYy5oZWlnaHQpOwogIGNvbnN0IHBhZEwgPSAyMTAsIHBhZFIgPSA0NCwgcGFkVCA9"
    "IDE4OwogIGNvbnN0IHJvd0ggPSBNYXRoLm1pbig0MCwgKGMuaGVpZ2h0IC0gcGFkVCAtIDEwKSAvIE1hdGgubWF4KGl0ZW1zLmxl"
    "bmd0aCwgMSkpOwogIGNvbnN0IHcgPSBjLndpZHRoIC0gcGFkTCAtIHBhZFI7CiAgaXRlbXMuZm9yRWFjaCgoaXQsIGkpID0+IHsK"
    "ICAgIGNvbnN0IHkgPSBwYWRUICsgaSAqIHJvd0g7CiAgICBjdHguZmlsbFN0eWxlID0gIiMwZjE3MmEiOyBjdHguZm9udCA9ICIx"
    "MnB4IHNhbnMtc2VyaWYiOyBjdHgudGV4dEFsaWduID0gInJpZ2h0IjsKICAgIGNvbnN0IGxibCA9IGl0LmxhYmVsLmxlbmd0aCA+"
    "IDI2ID8gaXQubGFiZWwuc2xpY2UoMCwgMjYpICsgIuKApiIgOiBpdC5sYWJlbDsKICAgIGN0eC5maWxsVGV4dChsYmwsIHBhZEwg"
    "LSAxMCwgeSArIDE4KTsKICAgIGN0eC5maWxsU3R5bGUgPSAiI2UyZThmMCI7IGN0eC5maWxsUmVjdChwYWRMLCB5ICsgNiwgdywg"
    "MTYpOwogICAgY3R4LmZpbGxTdHlsZSA9IGl0LmNvbG9yOyBjdHguZmlsbFJlY3QocGFkTCwgeSArIDYsIChpdC52YWx1ZSAvIDEw"
    "MCkgKiB3LCAxNik7CiAgICBjdHguZmlsbFN0eWxlID0gIiMwZjE3MmEiOyBjdHguZm9udCA9ICJib2xkIDExLjVweCBzYW5zLXNl"
    "cmlmIjsgY3R4LnRleHRBbGlnbiA9ICJsZWZ0IjsKICAgIGN0eC5maWxsVGV4dChgJHtpdC52YWx1ZX0lYCwgcGFkTCArIHcgKyA2"
    "LCB5ICsgMTgpOwogIH0pOwp9Cgppbml0KCk7Cjwvc2NyaXB0Pgo8L2JvZHk+CjwvaHRtbD4K"
)


def _get_embedded_html_bytes(kind: str) -> bytes:
    """Teacher yoki Director HTML sahifasini diskdan (bo'lsa) yoki ichki base64 zaxiradan qaytaradi."""
    if kind == "teacher":
        if os.path.exists(TEACHER_HTML_PATH):
            with open(TEACHER_HTML_PATH, "rb") as f:
                return f.read()
        return base64.b64decode(EMBEDDED_TEACHER_HTML_B64)
    if kind == "director":
        if os.path.exists(DIRECTOR_HTML_PATH):
            with open(DIRECTOR_HTML_PATH, "rb") as f:
                return f.read()
        return base64.b64decode(EMBEDDED_DIRECTOR_HTML_B64)
    return b""


def get_attestation_data() -> dict:
    """2026-yil bahorgi attestatsiya va 86+ ball olgan o'qituvchilar ma'lumotlarini qaytaradi."""
    if os.path.exists(ATTESTATION_DATA_PATH):
        try:
            with open(ATTESTATION_DATA_PATH, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return EMBEDDED_ATTESTATION_DATA


def get_teacher_webapp_url() -> str:
    """O'qituvchi (Pedagoglar attestatsiyasi) web platforma URL ni oladi."""
    custom = os.environ.get("TEACHER_WEBAPP_URL", "").strip()
    if custom:
        return custom
    base_url = os.environ.get("WEBAPP_BASE_URL", "").strip().rstrip("/")
    if base_url:
        return f"{base_url}/teacher"
    render_url = os.environ.get("RENDER_EXTERNAL_URL", "").strip().rstrip("/")
    if render_url:
        return f"{render_url}/teacher"
    return ""


def get_director_webapp_url() -> str:
    """Maktab rahbari (Direktor) web platforma URL ni oladi."""
    custom = os.environ.get("DIRECTOR_WEBAPP_URL", "").strip()
    if custom:
        return custom
    base_url = os.environ.get("WEBAPP_BASE_URL", "").strip().rstrip("/")
    if base_url:
        return f"{base_url}/director"
    render_url = os.environ.get("RENDER_EXTERNAL_URL", "").strip().rstrip("/")
    if render_url:
        return f"{render_url}/director"
    return ""


def _query_school_results(school_filter: str = "", limit: int = 200) -> dict:
    """Bot va web platformadan yig'ilgan o'quvchi hamda o'qituvchi natijalarini qaytaradi."""
    conn = get_conn()
    cur = conn.cursor()
    params = []
    where = ""
    if school_filter and school_filter != "Barchasi":
        where = "WHERE school = ?"
        params.append(school_filter)
    cur.execute(
        f"""
        SELECT user_id, full_name, role, school, category, subject, attempt_mode,
               correct_count, total_questions, score, max_score, percent, duration_sec,
               ai_summary, created_at
        FROM test_results
        {where}
        ORDER BY id DESC LIMIT ?
        """,
        (*params, limit),
    )
    rows = cur.fetchall()
    conn.close()

    items = []
    for r in rows:
        items.append({
            "user_id": r[0],
            "full_name": r[1],
            "role": r[2],
            "school": r[3],
            "category": r[4],
            "subject": r[5],
            "attempt_mode": r[6],
            "correct_count": r[7],
            "total_questions": r[8],
            "score": round(float(r[9] or 0), 2),
            "max_score": round(float(r[10] or 0), 2),
            "percent": round(float(r[11] or 0), 1),
            "duration_sec": int(r[12] or 0),
            "ai_summary": r[13] or "",
            "created_at": r[14] or "",
        })
    return {
        "ok": True,
        "school": school_filter or "Barchasi",
        "count": len(items),
        "students": [x for x in items if x["role"] == "oquvchi"],
        "teachers": [x for x in items if x["role"] == "oqituvchi"],
        "directors": [x for x in items if x["role"] == "direktor"],
        "all": items,
    }


class HealthCheckHandler(BaseHTTPRequestHandler):
    """24/7 Keep-Alive, /teacher va /director WebApp sahifalari hamda umumiy SQLite API serveri."""

    def _send_cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS, HEAD")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")

    def _send_json(self, payload: dict, status: int = 200):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self._send_cors()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_html_file(self, path: str, missing_msg: str):
        if os.path.exists(path):
            with open(path, "rb") as f:
                data = f.read()
            self.send_response(200)
            self._send_cors()
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        self.send_response(404)
        self._send_cors()
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.end_headers()
        self.wfile.write(missing_msg.encode("utf-8"))

    def do_OPTIONS(self):
        self.send_response(204)
        self._send_cors()
        self.end_headers()

    def do_GET(self):
        parsed = urlparse(self.path)
        path_only = parsed.path
        qs = parse_qs(parsed.query)

        if path_only in ("/teacher", "/teacher/", "/teacher_platform.html"):
            data = _get_embedded_html_bytes("teacher")
            self.send_response(200)
            self._send_cors()
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        if path_only in ("/director", "/director/", "/director_platform.html"):
            data = _get_embedded_html_bytes("director")
            self.send_response(200)
            self._send_cors()
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        if path_only == "/api/attestation-data":
            self._send_json(get_attestation_data())
            return
        if path_only == "/api/results":
            school = (qs.get("school", [""])[0] or "").strip()
            self._send_json(_query_school_results(school))
            return

        self.send_response(200)
        self._send_cors()
        self.send_header("Content-type", "text/plain; charset=utf-8")
        self.end_headers()
        self.wfile.write("Karmana Ta'lim Boti va Web Platformalari 24/7 faol ishlamoqda!".encode("utf-8"))

    def do_POST(self):
        parsed = urlparse(self.path)
        path_only = parsed.path
        length = int(self.headers.get("Content-Length", "0") or "0")
        raw = self.rfile.read(length) if length > 0 else b"{}"
        try:
            payload = json.loads(raw.decode("utf-8") or "{}")
        except Exception:
            self._send_json({"ok": False, "error": "Noto'g'ri JSON ma'lumot"}, 400)
            return

        if path_only == "/api/register":
            full_name = str(payload.get("full_name", "")).strip()
            role = str(payload.get("role", "oqituvchi")).strip()
            school = str(payload.get("school", "1-maktab")).strip()
            subject = str(payload.get("subject", "Matematika")).strip()
            raw_uid = payload.get("user_id")
            try:
                user_id = int(raw_uid) if raw_uid else abs(hash(f"{role}:{school}:{full_name}")) % 900000000 + 100000000
            except Exception:
                user_id = abs(hash(f"{role}:{school}:{full_name}")) % 900000000 + 100000000
            if not full_name:
                self._send_json({"ok": False, "error": "F.I.Sh. kiritilmadi"}, 400)
                return
            upsert_user(user_id, full_name, role, school, subject, "-")
            self._send_json({"ok": True, "user_id": user_id})
            return

        if path_only == "/api/save-result":
            full_name = str(payload.get("full_name", "Foydalanuvchi")).strip()
            role = str(payload.get("role", "oqituvchi")).strip()
            school = str(payload.get("school", "1-maktab")).strip()
            category = str(payload.get("category", "attestation")).strip()
            subject = str(payload.get("subject", "Matematika")).strip()
            title = str(payload.get("title", category)).strip()
            correct_count = int(payload.get("correct_count", 0) or 0)
            total_questions = int(payload.get("total_questions", 0) or 0)
            score = float(payload.get("score", 0.0) or 0.0)
            max_score = float(payload.get("max_score", 100.0) or 100.0)
            duration_sec = int(payload.get("duration_sec", 0) or 0)
            raw_uid = payload.get("user_id")
            try:
                user_id = int(raw_uid) if raw_uid else abs(hash(f"{role}:{school}:{full_name}")) % 900000000 + 100000000
            except Exception:
                user_id = abs(hash(f"{role}:{school}:{full_name}")) % 900000000 + 100000000

            if not get_user(user_id):
                upsert_user(user_id, full_name, role, school, subject, "-")

            first_time, mode, percent, cert_code, ai_summary, level_tag, pace_tag = record_test_result(
                user_id=user_id,
                full_name=full_name,
                role=role,
                school=school,
                category=category,
                subject=subject,
                title=title,
                correct_count=correct_count,
                total_questions=total_questions,
                score=score,
                max_score=max_score,
                duration_sec=duration_sec,
            )
            self._send_json({
                "ok": True,
                "first_time": first_time,
                "attempt_mode": mode,
                "percent": percent,
                "cert_code": cert_code,
                "level_tag": level_tag,
                "pace_tag": pace_tag,
                "ai_summary": ai_summary,
            })
            return

        self._send_json({"ok": False, "error": "Topilmadi"}, 404)

    def do_HEAD(self):
        self.send_response(200)
        self._send_cors()
        self.end_headers()

    def log_message(self, format, *args):
        return


def start_keep_alive_server():
    """Fon rejimida web-portni ochib turadi (Render Web Service / UptimeRobot uchun)."""
    port = int(os.environ.get("PORT", "8080"))
    try:
        server = HTTPServer(("0.0.0.0", port), HealthCheckHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        print(f"🌐 24/7 Keep-Alive server {port}-portda ishga tushdi.", flush=True)
    except Exception as exc:
        print(f"ℹ️ Keep-Alive server ogohlantirishi: {exc}", flush=True)


def get_env_or_prompt(key: str, label: str, default_val: str = "") -> str:
    """Muhit o'zgaruvchisini oladi yoki interaktiv konsoldan so'raydi."""
    val = os.environ.get(key, "").strip()
    if val:
        return val
    try:
        entered = input(f"{label} [{default_val}]: ").strip()
        return entered if entered else default_val
    except EOFError:
        return default_val


BOT_TOKEN = get_env_or_prompt("BOT_TOKEN", "Telegram Bot Token kiriting", "")
ADMIN_ID_RAW = get_env_or_prompt("ADMIN_ID", "Admin Telegram ID raqamini kiriting", str(DEFAULT_ADMIN_ID))

try:
    SUPER_ADMIN_ID = int(str(ADMIN_ID_RAW).strip()) if ADMIN_ID_RAW else DEFAULT_ADMIN_ID
except ValueError:
    SUPER_ADMIN_ID = DEFAULT_ADMIN_ID

if not BOT_TOKEN:
    raise RuntimeError("BOT_TOKEN kiritilmadi! Muhit o'zgaruvchisini bering yoki qiymat kiriting.")

DB_PATH = "karmana_talim_pro.db"
QUESTION_BANK_VERSION = 4

SCHOOLS = [f"{i}-maktab" for i in range(1, 34)]

SUBJECTS = [
    "Matematika",
    "Fizika",
    "Informatika",
    "Kimyo",
    "Biologiya",
    "Ona tili va adabiyot",
    "Tarix",
    "Geografiya",
    "Ingliz tili",
    "Rus tili",
    "Texnologiya",
    "Musiqa madaniyati",
    "Tasviriy san'at va chizmachilik",
    "Jismoniy tarbiya",
    "Tarbiya / Huquq",
]

SUBJECT_DIFFICULTY = {
    "Matematika": ("Murakkab (Aniq/Texnik)", 105),
    "Fizika": ("Murakkab (Aniq/Texnik)", 100),
    "Informatika": ("Murakkab (Aniq/Texnik)", 95),
    "Kimyo": ("Murakkab (Aniq/Texnik)", 100),
    "Biologiya": ("O'rta-murakkab (Tabiiy)", 80),
    "Ona tili va adabiyot": ("O'rta-murakkab (Filologik)", 75),
    "Tarix": ("O'rta (Ijtimoiy-gumanitar)", 70),
    "Geografiya": ("O'rta (Tabiiy-ijtimoiy)", 75),
    "Ingliz tili": ("O'rta-murakkab (Til)", 80),
    "Rus tili": ("O'rta-murakkab (Til)", 75),
    "Texnologiya": ("Yengil-o'rta (Amaliy)", 55),
    "Musiqa madaniyati": ("Yengil-o'rta (San'at)", 55),
    "Tasviriy san'at va chizmachilik": ("Yengil-o'rta (San'at)", 60),
    "Jismoniy tarbiya": ("Yengil (Amaliy/Nazariy)", 50),
    "Tarbiya / Huquq": ("O'rta (Ijtimoiy-huquqiy)", 65),
}

REAL_SUBJECT_ITEMS = {
    "Matematika": [
        ("2x + 6 = 14 tenglamaning ildizini toping.", "x = 4", ["x = 10", "x = 2", "x = -4"]),
        ("Kvadratning tomoni 6 sm bo'lsa, uning yuzini toping.", "36 sm^2", ["24 sm^2", "12 sm^2", "18 sm^2"]),
        ("15 va 20 sonlarining eng katta umumiy bo'luvchisini (EKUB) toping.", "5", ["60", "10", "15"]),
        ("Teng yonli uchburchakning asosidagi burchagi 50° bo'lsa, uchidagi burchagini toping.", "80°", ["50°", "130°", "65°"]),
        ("0.25 kasrni foiz ko'rinishida ifodalang.", "25%", ["2.5%", "250%", "0.25%"]),
        ("f(x) = 3x - 5 funksiya uchun f(4) ning qiymatini toping.", "7", ["17", "12", "-7"]),
    ],
    "Fizika": [
        ("Nyutonning ikkinchi qonuni formulasini ko'rsating.", "F = m * a", ["F = m / g", "A = F * S", "P = m * g"]),
        ("Elektr tokining kuchi qaysi birlikda o'lchanadi?", "Amper (A)", ["Volt (V)", "Om (Om)", "Joul (J)"]),
        ("Jism 20 m/s tezlik bilan 3 sekund tekis harakatlansa, qanday yo'l o'tadi?", "60 m", ["23 m", "6.67 m", "120 m"]),
        ("Zichlik qaysi formula bilan aniqlanadi?", "rho = m / V", ["rho = m * V", "rho = V / m", "rho = F / S"]),
        ("Kuch momenti qaysi harf bilan belgilanadi?", "M", ["N", "Q", "I"]),
    ],
    "Informatika": [
        ("1 bayt necha bitdan iborat?", "8 bit", ["10 bit", "16 bit", "1024 bit"]),
        ("Algoritmning asosiy xossalaridan biri qaysi?", "Diskretlik va aniqlik", ["Tasodifiylik", "Cheksizlik", "Faqat grafik ko'rinish"]),
        ("O'nlik sanoq sistemasidagi 10 soni ikkilik sanoq sistemasida qanday yoziladi?", "1010", ["1100", "1001", "1110"]),
        ("Python tilida ro'yxat (list) oxiriga element qo'shish metodi qaysi?", "append()", ["push()", "add()", "insert_end()"]),
    ],
    "Kimyo": [
        ("Suv molekulasining kimyoviy formulasini ko'rsating.", "H2O", ["CO2", "NaCl", "H2SO4"]),
        ("Davriy jadvalda kislorodning tartib raqami nechaga teng?", "8", ["6", "16", "12"]),
        ("Osh tuzining kimyoviy formulasi qaysi?", "NaCl", ["KCl", "CaCO3", "NaOH"]),
        ("Neytral muhitda lakmus qanday rangda bo'ladi?", "Binafsha", ["Qizil", "Ko'k", "Sariq"]),
    ],
    "Biologiya": [
        ("Hujayrada energiya sintezlovchi organoid qaysi?", "Mitoxondriya", ["Ribosoma", "Lizosoma", "Vakuola"]),
        ("O'simliklarda fotosintez jarayoni asosan qaysi qismda kechadi?", "Bargdagi xloroplastlarda", ["Ildiz tukchalarida", "Po'stloq tolalarida", "Urug' po'stida"]),
        ("Inson yuragi necha kamerali?", "4 kamerali", ["2 kamerali", "3 kamerali", "5 kamerali"]),
    ],
    "Ona tili va adabiyot": [
        ("Gapning bosh bo'laklari qaysilar?", "Ega va kesim", ["Aniqlovchi va to'ldiruvchi", "Hol va undalma", "Kirish so'z va bog'lovchi"]),
        ("'Xamsa' dostonlar turkumining muallifi kim?", "Alisher Navoiy", ["Lutfiy", "Boborahim Mashrab", "Ogahiy"]),
        ("Mustaqil so'z turkumi qaysi qatorda berilgan?", "Ot, sifat, son, fe'l", ["Bog'lovchi, ko'makchi, yuklama", "Undov, taqlid, modal", "Old qo'shimcha, affiks"]),
    ],
    "Tarix": [
        ("Amir Temur davlatining poytaxti qaysi shahar bo'lgan?", "Samarqand", ["Buxoro", "Xiva", "Qo'qon"]),
        ("O'zbekiston Respublikasi Konstitutsiyasi qabul qilingan sana qaysi?", "8-dekabr", ["1-sentabr", "31-avgust", "21-mart"]),
        ("Jadidchilik harakatining ko'zga ko'ringan namoyandasi kim?", "Mahmudxo'ja Behbudiy", ["Jaloliddin Manguberdi", "Mirzo Ulug'bek", "Abu Rayhon Beruniy"]),
    ],
    "Geografiya": [
        ("Dunyo okeanidagi eng katta materik qaysi?", "Yevrosiyo", ["Afrika", "Shimoliy Amerika", "Avstraliya"]),
        ("Yer ekvatorining uzunligi taxminan qancha?", "40 000 km", ["10 000 km", "25 000 km", "60 000 km"]),
        ("O'zbekistonning eng yirik daryolari qaysilar?", "Amudaryo va Sirdaryo", ["Zarafshon va Chirchiq", "Surxondaryo va Qashqadaryo", "Naryn va Qoradaryo"]),
    ],
    "Ingliz tili": [
        ("Choose the correct form: 'She ____ to school every day.'", "goes", ["go", "going", "gone"]),
        ("Which word is a synonym of 'happy'?", "joyful", ["angry", "tired", "afraid"]),
        ("Choose the correct past tense of 'write':", "wrote", ["writed", "written", "writing"]),
    ],
    "Rus tili": [
        ("Укажите слово с чередующейся гласной в корне:", "загорать", ["горный", "горевать", "гористый"]),
        ("Какой член предложения отвечает на вопросы «кто? что?» и обозначает предмет речи?", "Подлежащее", ["Сказуемое", "Определение", "Обстоятельство"]),
        ("Выберите слово, в котором пишется «Ь» (мягкий знак):", "ночь", ["врач", "товарищ", "этаж"]),
        ("Какая часть речи обозначает признак предмета?", "Имя прилагательное", ["Имя числительное", "Местоимение", "Наречие"]),
    ],
    "Texnologiya": [
        ("Yog'och materiallarni silliqlash va pardozlashda qaysi asbob qo'llaniladi?", "Jilvir qog'oz (shkurka)", ["Bolg'a", "Ombur", "Qisqich"]),
        ("Tikuv mashinasida ip tarangligini rostlash nimaga xizmat qiladi?", "Chokning bir tekis va mustahkam chiqishiga", ["Ignani sindirishga", "Gazlamani kesishga", "Matorni o'chirishga"]),
        ("Pazandachilikda sabzavotlarni yuvgandan keyin qanday ishlov beriladi?", "Tozalash va kesish", ["Quritish va muzlatish", "Qovurish va tuzlash", "Qaynatish va suzish"]),
        ("Elektr asboblari bilan ishlashda birinchi navbatda nimaga rioya qilinadi?", "Texnika xavfsizligi qoidalariga", ["Ishni tez tugatishga", "Asbobni qizdirishga", "Simni tortishga"]),
    ],
    "Musiqa madaniyati": [
        ("Notaning balandligi va o'rnini ko'rsatuvchi maxsus belgi nima deyiladi?", "Kalit (masalan, skripka kaliti)", ["Pauza", "Takt chizig'i", "Dinamik belgi"]),
        ("O'zbek an'anaviy musiqasidagi eng yirik mumtoz turkum qaysi?", "Shashmaqom", ["Vals", "Simfoniya", "Opera"]),
        ("Tovushning qisqa yoki uzoq cho'zilishi musiqada nima bilan belgilanadi?", "Nota cho'zilimi (butun, yarim, chorak va h.k.)", ["Tembr", "Registr", "Akustika"]),
        ("Musiqiy asarning qattiq yoki mayin ijro etilishini bildiruvchi belgilar qaysi?", "Dinamik belgilar (piano, forte)", ["Metronom", "Armatura", "Transpozitsiya"]),
    ],
    "Tasviriy san'at va chizmachilik": [
        ("Asosiy (birlamchi) ranglar qaysilar?", "Qizil, sariq, ko'k", ["Yashil, binafsha, zarg'aldoq", "Oq, qora, kulrang", "Pushti, jigarrang, havorang"]),
        ("Chizmachilikda buyumning ko'rinadigan kontur chizig'i qaysi chiziq bilan chiziladi?", "Yaxlit asosiy yo'g'on chiziq", ["Ingichka shtrix chiziq", "Nuqtali chiziq", "To'lqinsimon chiziq"]),
        ("Uzoqlashgan narsalarning ko'zga kichik bo'lib ko'rinishi qaysi qonuniyatga bog'liq?", "Perspektiva qonuniyatiga", ["Simmetriya qonuniyatiga", "Proportsiya qonuniyatiga", "Kontrastga"]),
        ("Issiq ranglar guruhiga qaysi ranglar kiradi?", "Qizil, sariq, to'q sariq", ["Ko'k, havorang, binafsha", "Kulrang, oq, qora", "Yashil-ko'k, moviy"]),
    ],
    "Jismoniy tarbiya": [
        ("Yengil atletikada estafeta tayoqchasini uzatish qaysi zonada amalga oshiriladi?", "Maxsus belgilangan uzatish zonasida", ["Start chizig'idan oldin", "Finishdan keyin", "Hakamlarga topshirish joyida"]),
        ("Futbolda darvozabon jarima maydoni ichida to'pni qo'l bilan ushlashi mumkinmi?", "Ha, ushlashi mumkin", ["Yo'q, faqat oyoqda o'ynaydi", "Faqat burchak zarbasida", "Faqat penaltida"]),
        ("Chidamlilik sifatini rivojlantirish uchun qaysi mashg'ulot samaraliroq?", "Uzoq masofaga bir maromda yugurish", ["5 metrga sakrash", "1 sekundlik kuchlanish", "Faqat cho'zilish mashqi"]),
        ("Mashg'ulot oldidan chigil yozdi (razminka) mashqlarining asosiy vazifasi nima?", "Organizmni yuklamaga tayyorlash va jarohatlanishning oldini olish", ["Musobaqa vaqtini to'xtatish", "Charchoqni kuchaytirish", "To'pni almashtirish"]),
    ],
    "Tarbiya / Huquq": [
        ("O'zbekiston Respublikasida davlat hokimiyatining birdan-bir manbai nima?", "Xalq", ["Vazirliklar", "Hokimliklar", "Sud organlari"]),
        ("Voyaga yetmagan shaxslarning huquq va manfaatlarini himoya qilish nimaga asoslanadi?", "Qonunchilik va bola huquqlari kafolatlariga", ["Faqat og'zaki kelishuvga", "Tasodifiy qoidalarga", "Ish haqi miqdoriga"]),
        ("Fuqarolarning o'z majburiyatlarini vijdonan bajarishi jamiyatda nimani mustahkamlaydi?", "Qonun ustuvorligi va o'zaro ishonchni", ["Huquqbuzarlikni", "Beparvolikni", "Tartibsizlikni"]),
        ("Inson huquqlari va erkinliklari qaysi hujjatda oliy qadriyat sifatida mustahkamlangan?", "O'zbekiston Respublikasi Konstitutsiyasida", ["Mehnat daftarida", "Reklama bukletida", "Kundalik daftarda"]),
    ],
}

REAL_PEDAGOGY_ITEMS = [
    (
        "Darsda o'quvchilarning mustaqil fikrlashi va amaliy ko'nikmalarini rivojlantirish uchun qaysi yondashuv eng samarali?",
        "Faol va interfaol metodlar asosida formativ baholash",
        ["Faqat dars oxirida yodlangan qoidalarni so'rash", "Barcha o'quvchilarga bir xil shablon baho qo'yish", "Dars davomida savol-javob o'tkazmaslik"],
    ),
    (
        "Formativ baholashning asosiy maqsadi nimadan iborat?",
        "O'quvchining o'quv jarayonidagi o'sishini kuzatish va o'z vaqtida yo'naltirish",
        ["Faqat chorak oxirida yakuniy ball qo'yish", "O'quvchilarni sinfdan chetlatish", "Faqat darslikdagi sanalarni yodlatish"],
    ),
    (
        "Differensial ta'lim nima?",
        "O'quvchilarning qobiliyati va tayyorgarlik darajasiga mos topshiriqlar berish",
        ["Barcha o'quvchilarga bir xil murakkablikdagi vazifa berish", "Faqat a'lochi o'quvchilar bilan ishlash", "Darsni faqat mustaqil o'qishga topshirish"],
    ),
]


def esc(text: object) -> str:
    """HTML formatlashda xavfsiz matn qaytaradi."""
    return html.escape(str(text or ""))


def get_conn():
    """SQLite ulanishini yaratadi."""
    return sqlite3.connect(DB_PATH, check_same_thread=False)


def init_db():
    """Jadvallarni yaratadi, ustunlarni tekshiradi va savollar bankini to'ldiradi."""
    conn = get_conn()
    cur = conn.cursor()

    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS meta_info (
            m_key TEXT PRIMARY KEY,
            m_val TEXT
        )
        """
    )

    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY,
            full_name TEXT,
            role TEXT,
            school TEXT,
            subject TEXT,
            class_grade TEXT,
            total_points REAL DEFAULT 0.0,
            attempts_count INTEGER DEFAULT 0,
            created_at TEXT
        )
        """
    )

    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS test_results (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            full_name TEXT,
            role TEXT,
            school TEXT,
            category TEXT,
            subject TEXT,
            attempt_mode TEXT,
            correct_count INTEGER,
            total_questions INTEGER,
            score REAL,
            max_score REAL,
            percent REAL,
            duration_sec INTEGER DEFAULT 0,
            ai_summary TEXT,
            cert_code TEXT,
            created_at TEXT
        )
        """
    )

    cur.execute("PRAGMA table_info(test_results)")
    existing_cols = {row[1] for row in cur.fetchall()}
    if "duration_sec" not in existing_cols:
        cur.execute("ALTER TABLE test_results ADD COLUMN duration_sec INTEGER DEFAULT 0")
    if "ai_summary" not in existing_cols:
        cur.execute("ALTER TABLE test_results ADD COLUMN ai_summary TEXT DEFAULT ''")

    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS questions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            category TEXT,
            subject TEXT,
            difficulty TEXT,
            question_text TEXT,
            opt_a TEXT,
            opt_b TEXT,
            opt_c TEXT,
            opt_d TEXT,
            correct_opt TEXT,
            weight REAL DEFAULT 1.0,
            time_sec INTEGER DEFAULT 60
        )
        """
    )

    conn.commit()
    seed_questions_if_empty(conn)
    conn.close()


def _distribute_options(correct_text: str, wrong_texts: list[str], seed_key: int):
    """To'g'ri va noto'g'ri variantlarni A, B, C, D o'rinlariga muvozanatli taqsimlaydi."""
    letters = ["A", "B", "C", "D"]
    target_idx = (seed_key * 7 + 3) % 4
    correct_letter = letters[target_idx]

    rotated_wrong = wrong_texts[:]
    shift = seed_key % len(rotated_wrong)
    rotated_wrong = rotated_wrong[shift:] + rotated_wrong[:shift]

    slots = [""] * 4
    slots[target_idx] = correct_text
    w_i = 0
    for i in range(4):
        if i != target_idx:
            slots[i] = rotated_wrong[w_i]
            w_i += 1

    return slots[0], slots[1], slots[2], slots[3], correct_letter


def _make_clean_question_bank(
    category: str,
    subject: str,
    count: int,
    difficulty: str,
    weight: float,
    time_sec: int,
    is_pedagogy: bool = False,
):
    """Berilgan fan va bo'lim uchun savollar ro'yxatini shakllantiradi."""
    rows = []
    source_pool = REAL_PEDAGOGY_ITEMS if is_pedagogy else REAL_SUBJECT_ITEMS.get(subject, [])

    for idx in range(1, count + 1):
        if source_pool:
            base_q, correct_ans, wrong_ans = source_pool[(idx - 1) % len(source_pool)]
            q_text = f"{idx}. {base_q}"
            if idx > len(source_pool):
                q_text = f"{idx}. [{subject} — {idx}-savol] {base_q}"
        else:
            q_text = f"{idx}. {subject} fani bo'yicha nazariy va amaliy bilimlarni tekshiruvchi {idx}-savol."
            correct_ans = f"{subject} fanining asosiy qonuniyatiga mos to'g'ri javob"
            wrong_ans = [
                f"{subject} fanidagi boshqa mavzuga oid chalg'ituvchi javob",
                "Shartdagi kattaliklar teskari olingan noto'g'ri javob",
                "Qisman to'g'ri, ammo yakuniy xulosasi xato javob",
            ]

        seed_val = sum(ord(ch) for ch in f"{category}:{subject}:{idx}") + idx
        opt_a, opt_b, opt_c, opt_d, correct_opt = _distribute_options(correct_ans, wrong_ans, seed_val)

        rows.append(
            (
                category,
                subject,
                difficulty,
                q_text,
                opt_a,
                opt_b,
                opt_c,
                opt_d,
                correct_opt,
                weight,
                time_sec,
            )
        )
    return rows


def seed_questions_if_empty(conn):
    """Savollar bazasi bo'sh bo'lsa yoki versiyasi yangilangan bo'lsa bazani to'ldiradi."""
    cur = conn.cursor()
    cur.execute("SELECT m_val FROM meta_info WHERE m_key = 'q_bank_version'")
    ver_row = cur.fetchone()
    current_ver = int(ver_row[0]) if ver_row and str(ver_row[0]).isdigit() else 0

    cur.execute("SELECT COUNT(*) FROM questions")
    existing_count = cur.fetchone()[0]

    if existing_count > 0 and current_ver >= QUESTION_BANK_VERSION:
        cur.execute("SELECT COUNT(DISTINCT correct_opt) FROM questions")
        if cur.fetchone()[0] > 1:
            return

    cur.execute("DELETE FROM questions")
    conn.commit()

    all_rows = []
    for subj in SUBJECTS:
        diff_label, base_sec = SUBJECT_DIFFICULTY[subj]

        all_rows.extend(
            _make_clean_question_bank("attestation_subject", subj, 40, diff_label, 2.0, base_sec, is_pedagogy=False)
        )
        all_rows.extend(
            _make_clean_question_bank("attestation_pedagogy", subj, 10, diff_label, 2.0, 60, is_pedagogy=True)
        )
        all_rows.extend(
            _make_clean_question_bank("qualification_subject", subj, 20, diff_label, 1.0, base_sec, is_pedagogy=False)
        )
        all_rows.extend(
            _make_clean_question_bank("qualification_method", subj, 5, diff_label, 1.0, 60, is_pedagogy=True)
        )
        all_rows.extend(
            _make_clean_question_bank("teacher_dtm", subj, 30, diff_label, 1.0, base_sec, is_pedagogy=False)
        )
        all_rows.extend(
            _make_clean_question_bank("abitur_main", subj, 30, diff_label, 3.1, base_sec, is_pedagogy=False)
        )
        all_rows.extend(
            _make_clean_question_bank("abitur_compulsory", subj, 10, diff_label, 2.1, 60, is_pedagogy=False)
        )
        all_rows.extend(
            _make_clean_question_bank("olympiad", subj, 10, diff_label, 0.9, max(45, base_sec - 15), is_pedagogy=False)
        )
        all_rows.extend(
            _make_clean_question_bank("olympiad", subj, 10, diff_label, 1.5, base_sec, is_pedagogy=False)
        )
        all_rows.extend(
            _make_clean_question_bank("olympiad", subj, 10, diff_label, 2.6, base_sec + 25, is_pedagogy=False)
        )

    cur.executemany(
        """
        INSERT INTO questions (
            category, subject, difficulty, question_text,
            opt_a, opt_b, opt_c, opt_d, correct_opt, weight, time_sec
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        all_rows,
    )
    cur.execute(
        "INSERT OR REPLACE INTO meta_info (m_key, m_val) VALUES ('q_bank_version', ?)",
        (str(QUESTION_BANK_VERSION),),
    )
    conn.commit()


def get_user(user_id: int):
    """Foydalanuvchi profilini bazadan oladi; SUPER_ADMIN_ID bo'lsa rolini admin qilib sinxronlaydi."""
    conn = get_conn()
    cur = conn.cursor()
    cur.execute("SELECT * FROM users WHERE user_id = ?", (user_id,))
    row = cur.fetchone()
    conn.close()
    if row and SUPER_ADMIN_ID and int(user_id) == int(SUPER_ADMIN_ID) and row[2] != "admin":
        conn = get_conn()
        cur = conn.cursor()
        cur.execute("UPDATE users SET role = 'admin' WHERE user_id = ?", (user_id,))
        conn.commit()
        conn.close()
        row = (row[0], row[1], "admin", row[3], row[4], row[5], row[6], row[7], row[8])
    return row


def upsert_user(user_id: int, full_name: str, role: str, school: str, subject: str, class_grade: str = "-"):
    """Foydalanuvchi ma'lumotlarini bazaga qo'shadi yoki yangilaydi."""
    conn = get_conn()
    cur = conn.cursor()
    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    cur.execute("SELECT user_id FROM users WHERE user_id = ?", (user_id,))
    exists = cur.fetchone()
    if exists:
        cur.execute(
            """
            UPDATE users
            SET full_name = ?, role = ?, school = ?, subject = ?, class_grade = ?
            WHERE user_id = ?
            """,
            (full_name, role, school, subject, class_grade, user_id),
        )
    else:
        cur.execute(
            """
            INSERT INTO users (user_id, full_name, role, school, subject, class_grade, total_points, attempts_count, created_at)
            VALUES (?, ?, ?, ?, ?, ?, 0.0, 0, ?)
            """,
            (user_id, full_name, role, school, subject, class_grade, now),
        )
    conn.commit()
    conn.close()


def has_previous_attempt(user_id: int, category: str, subject: str) -> bool:
    """Foydalanuvchi ushbu bo'lim va fandan avval test ishlaganini tekshiradi."""
    conn = get_conn()
    cur = conn.cursor()
    cur.execute(
        "SELECT COUNT(*) FROM test_results WHERE user_id = ? AND category = ? AND subject = ?",
        (user_id, category, subject),
    )
    cnt = cur.fetchone()[0]
    conn.close()
    return cnt > 0


def format_duration(seconds: int) -> str:
    """Sekundlarni o'qishga qulay soat/daqiqa/soniya ko'rinishiga keltiradi."""
    sec = max(0, int(seconds or 0))
    mins, rem = divmod(sec, 60)
    hrs, mins = divmod(mins, 60)
    if hrs > 0:
        return f"{hrs} soat {mins} daq {rem} son"
    if mins > 0:
        return f"{mins} daq {rem} son"
    return f"{rem} soniya"


def ai_analyze_attempt(
    full_name: str,
    role: str,
    school: str,
    title: str,
    subject: str,
    correct_count: int,
    total_questions: int,
    score: float,
    max_score: float,
    percent: float,
    duration_sec: int,
    attempt_mode: str,
):
    """Har bir test jarayonini vaqt, tezlik, foiz va anomal signallar bo'yicha SI tahlil qiladi."""
    sec_per_q = round(duration_sec / total_questions, 1) if total_questions > 0 else 0.0
    _, recommended_sec_per_q = SUBJECT_DIFFICULTY.get(subject, ("Standart", 70))

    if percent >= 90:
        level_tag = "A'lo daraja (Yuqori o'zlashtirish)"
    elif percent >= 80:
        level_tag = "Sertifikat darajasi (Mustahkam bilim)"
    elif percent >= 60:
        level_tag = "Qoniqarli / O'rta daraja (Mavzularni mustahkamlash zarur)"
    else:
        level_tag = "Past ko'rsatkich (Baza va metodika ustida ishlash kerak)"

    if total_questions > 0 and duration_sec < total_questions * 3:
        pace_tag = f"⚠️ Juda tezkor ({sec_per_q} son/savol — shoshqaloqlik yoki tasodifiy bosish ehtimoli)"
    elif sec_per_q <= recommended_sec_per_q:
        pace_tag = f"⚡ Optimal sur'at ({sec_per_q} son/savol; tavsiya: {recommended_sec_per_q} son/savol)"
    else:
        pace_tag = f"🐢 Sekinroq sur'at ({sec_per_q} son/savol; tavsiya: {recommended_sec_per_q} son/savol)"

    anomaly_note = ""
    if "MASHQ" in attempt_mode.upper():
        anomaly_note = " | ℹ️ Qayta urinish (mashq) sifatida qayd etildi."
    elif total_questions >= 10 and duration_sec < 15 and percent >= 70:
        anomaly_note = " | 🚨 Diqqat: Juda qisqa vaqtda yuqori natija — nazoratga olish tavsiya etiladi."

    ai_text = (
        f"🤖 <b>SI Tahlil:</b> {esc(full_name)} ({esc(role)}, {esc(school)}) — <b>{esc(title)}</b>\n"
        f"• Vaqt sarfi: <b>{esc(format_duration(duration_sec))}</b> ({esc(pace_tag)})\n"
        f"• Natija: <b>{correct_count}/{total_questions}</b> to'g'ri | <b>{score:.1f}/{max_score:.1f}</b> ball (<b>{percent:.1f}%</b>)\n"
        f"• Baho xulosasi: <b>{esc(level_tag)}</b>{esc(anomaly_note)}"
    )
    return ai_text, level_tag, pace_tag


def build_ai_admin_report(limit: int = 12) -> str:
    """Admin uchun SI tahlil hisobotini tuzadi."""
    conn = get_conn()
    cur = conn.cursor()

    cur.execute(
        """
        SELECT COUNT(*), COALESCE(AVG(duration_sec), 0), COALESCE(AVG(percent), 0),
               SUM(CASE WHEN percent >= 80 THEN 1 ELSE 0 END)
        FROM test_results
        """
    )
    total_tests, avg_dur, avg_pct, cert_cnt = cur.fetchone()
    total_tests = total_tests or 0
    avg_dur = int(round(avg_dur or 0))
    avg_pct = round(float(avg_pct or 0.0), 1)
    cert_cnt = cert_cnt or 0

    cur.execute(
        """
        SELECT full_name, role, school, category, subject, correct_count,
               total_questions, score, max_score, percent, duration_sec,
               attempt_mode, ai_summary, created_at
        FROM test_results
        ORDER BY id DESC LIMIT ?
        """,
        (limit,),
    )
    recent_rows = cur.fetchall()

    cur.execute(
        """
        SELECT school, COUNT(*) AS cnt, ROUND(AVG(percent), 1) AS avg_p, ROUND(AVG(duration_sec), 0) AS avg_d
        FROM test_results
        GROUP BY school
        ORDER BY avg_p DESC, cnt DESC
        LIMIT 5
        """
    )
    top_schools = cur.fetchall()

    cur.execute(
        """
        SELECT subject, COUNT(*) AS cnt, ROUND(AVG(percent), 1) AS avg_p
        FROM test_results
        GROUP BY subject
        ORDER BY avg_p ASC
        LIMIT 3
        """
    )
    weak_subjects = cur.fetchall()
    conn.close()

    if total_tests == 0:
        return (
            "🤖 <b>SI TAHLIL MARKAZI (ADMIN)</b>\n\n"
            "Hozircha bazada tahlil qilinadigan test jarayonlari mavjud emas."
        )

    lines = [
        "🤖 <b>SUN'IY INTELLEKT — JARAYONLAR TAHLILI (ADMIN)</b>\n",
        f"📊 Jami tahlil qilingan testlar: <b>{total_tests} ta</b>",
        f"⏱ O'rtacha test ishlash vaqti: <b>{esc(format_duration(avg_dur))}</b>",
        f"📈 O'rtacha o'zlashtirish: <b>{avg_pct}%</b> | 🏅 80%+ natijalar: <b>{cert_cnt} ta</b>\n",
    ]

    if top_schools:
        lines.append("🏫 <b>Eng yuqori o'rtacha foiz ko'rsatgan maktablar:</b>")
        for sch, cnt, ap, ad in top_schools:
            lines.append(f"• {esc(sch)}: <b>{ap}%</b> ({cnt} test, o'rtacha {esc(format_duration(int(ad or 0)))})")
        lines.append("")

    if weak_subjects:
        lines.append("📉 <b>Qo'shimcha metodik yordam talab etuvchi fanlar (SI tavsiyasi):</b>")
        for subj, cnt, ap in weak_subjects:
            lines.append(f"• {esc(subj)}: o'rtacha <b>{ap}%</b> ({cnt} test)")
        lines.append("")

    lines.append(f"📝 <b>Oxirgi {len(recent_rows)} ta test jarayoni tafsiloti:</b>")
    for name, role, sch, _cat, subj, corr, tot, sc, mx, pct, dur, mode, ai_sum, dt in recent_rows:
        if ai_sum:
            lines.append(f"\n{ai_sum}\n🕒 Sana: <i>{esc(dt)}</i>")
        else:
            lines.append(
                f"\n• <b>{esc(name)}</b> ({esc(role)}, {esc(sch)}) — <b>{esc(subj)}</b>\n"
                f"  Natija: <b>{corr}/{tot}</b> ({sc}/{mx} ball, <b>{pct}%</b>) | Vaqt: <b>{esc(format_duration(dur))}</b> | {esc(mode)} | <i>{esc(dt)}</i>"
            )

    full_report = "\n".join(lines)
    if len(full_report) > 3950:
        full_report = full_report[:3920] + "\n\n<i>... (To'liq jadvalni Excel Hisobot orqali yuklab oling)</i>"
    return full_report


def build_full_admin_statistics() -> str:
    """Admin uchun barcha foydalanuvchilar, testlar, vaqt va reyting statistikasini tuzadi."""
    conn = get_conn()
    cur = conn.cursor()

    cur.execute("SELECT COUNT(*) FROM users")
    total_users = cur.fetchone()[0] or 0

    cur.execute("SELECT role, COUNT(*) FROM users GROUP BY role")
    role_counts = {r[0]: r[1] for r in cur.fetchall()}

    cur.execute("SELECT COUNT(DISTINCT school) FROM users WHERE school IS NOT NULL AND school != ''")
    active_schools = cur.fetchone()[0] or 0

    cur.execute("SELECT COUNT(*) FROM questions")
    total_questions = cur.fetchone()[0] or 0

    cur.execute(
        """
        SELECT COUNT(*), COALESCE(AVG(score), 0), COALESCE(AVG(percent), 0),
               COALESCE(SUM(duration_sec), 0), COALESCE(AVG(duration_sec), 0),
               SUM(CASE WHEN percent >= 80 THEN 1 ELSE 0 END)
        FROM test_results
        """
    )
    res_cnt, avg_score, avg_pct, sum_dur, avg_dur, cert_cnt = cur.fetchone()
    res_cnt = res_cnt or 0
    avg_score = round(float(avg_score or 0.0), 2)
    avg_pct = round(float(avg_pct or 0.0), 1)
    sum_dur = int(sum_dur or 0)
    avg_dur = int(round(avg_dur or 0))
    cert_cnt = cert_cnt or 0

    cur.execute(
        """
        SELECT full_name, school, subject, total_points, attempts_count
        FROM users
        ORDER BY total_points DESC
        LIMIT 5
        """
    )
    top_users = cur.fetchall()

    cur.execute(
        """
        SELECT school, COUNT(*) AS u_cnt, COALESCE(SUM(total_points), 0.0) AS pts
        FROM users
        GROUP BY school
        ORDER BY pts DESC
        LIMIT 5
        """
    )
    top_schools = cur.fetchall()

    cur.execute(
        """
        SELECT subject, COUNT(*) AS t_cnt, ROUND(AVG(percent), 1) AS avg_p
        FROM test_results
        GROUP BY subject
        ORDER BY t_cnt DESC, avg_p DESC
        LIMIT 5
        """
    )
    top_subjects = cur.fetchall()
    conn.close()

    lines = [
        "📊 <b>ADMIN — BARCHA STATISTIK MA'LUMOTLAR</b>\n",
        "👥 <b>Foydalanuvchilar statistikasi:</b>",
        f"• Jami ro'yxatdan o'tganlar: <b>{total_users} nafar</b>",
        f"• O'quvchilar: <b>{role_counts.get('oquvchi', 0)} nafar</b>",
        f"• O'qituvchilar: <b>{role_counts.get('oqituvchi', 0)} nafar</b>",
        f"• Direktorlar: <b>{role_counts.get('direktor', 0)} nafar</b>",
        f"• Faol maktablar: <b>{active_schools} / 33</b>\n",
        "📝 <b>Testlar va natijalar statistikasi:</b>",
        f"• Bazadagi jami savollar: <b>{total_questions} ta</b>",
        f"• Ishlangan testlar soni: <b>{res_cnt} ta</b>",
        f"• O'rtacha ball: <b>{avg_score}</b> | O'rtacha o'zlashtirish: <b>{avg_pct}%</b>",
        f"• Sertifikat (80%+) olganlar: <b>{cert_cnt} ta</b>",
        f"• Umumiy sarflangan vaqt: <b>{esc(format_duration(sum_dur))}</b>",
        f"• O'rtacha 1 ta test vaqti: <b>{esc(format_duration(avg_dur))}</b>\n",
    ]

    if top_users:
        lines.append("🏆 <b>TOP-5 Eng yuqori ball to'plagan foydalanuvchilar:</b>")
        for idx, (u_name, u_sch, u_subj, u_pts, u_att) in enumerate(top_users, start=1):
            lines.append(
                f"{idx}. <b>{esc(u_name)}</b> ({esc(u_sch)}, {esc(u_subj)}) — <b>{round(float(u_pts or 0), 2)}</b> ball ({u_att} urinish)"
            )
        lines.append("")

    if top_schools:
        lines.append("🏫 <b>TOP-5 Maktablar (reyting bali bo'yicha):</b>")
        for idx, (s_name, s_users, s_pts) in enumerate(top_schools, start=1):
            lines.append(f"{idx}. <b>{esc(s_name)}</b> — <b>{round(float(s_pts or 0), 2)}</b> ball ({s_users} foydalanuvchi)")
        lines.append("")

    if top_subjects:
        lines.append("📚 <b>Eng ko'p ishlangan fanlar:</b>")
        for subj_name, t_cnt, avg_p in top_subjects:
            lines.append(f"• <b>{esc(subj_name)}</b>: {t_cnt} ta test (o'rtacha <b>{avg_p}%</b>)")

    text = "\n".join(lines)
    if len(text) > 3950:
        text = text[:3920] + "\n\n<i>... (Batafsil ma'lumotlar Excel Hisobotda)</i>"
    return text


def record_test_result(
    user_id: int,
    full_name: str,
    role: str,
    school: str,
    category: str,
    subject: str,
    title: str,
    correct_count: int,
    total_questions: int,
    score: float,
    max_score: float,
    duration_sec: int,
):
    """Test natijasini va SI tahlilini bazaga saqlaydi."""
    first_time = not has_previous_attempt(user_id, category, subject)
    attempt_mode = "ASOSIY (Reytingga kiradi)" if first_time else "MASHQ (Qayta urinish)"
    percent = round((score / max_score) * 100.0, 1) if max_score > 0 else 0.0
    cert_code = f"KRM-{uuid.uuid4().hex[:8].upper()}" if percent >= 80.0 else ""

    ai_summary, level_tag, pace_tag = ai_analyze_attempt(
        full_name=full_name,
        role=role,
        school=school,
        title=title,
        subject=subject,
        correct_count=correct_count,
        total_questions=total_questions,
        score=score,
        max_score=max_score,
        percent=percent,
        duration_sec=duration_sec,
        attempt_mode=attempt_mode,
    )

    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    conn = get_conn()
    cur = conn.cursor()
    cur.execute(
        """
        INSERT INTO test_results (
            user_id, full_name, role, school, category, subject,
            attempt_mode, correct_count, total_questions, score, max_score,
            percent, duration_sec, ai_summary, cert_code, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            user_id,
            full_name,
            role,
            school,
            category,
            subject,
            attempt_mode,
            correct_count,
            total_questions,
            score,
            max_score,
            percent,
            duration_sec,
            ai_summary,
            cert_code,
            now,
        ),
    )

    if first_time:
        cur.execute(
            """
            UPDATE users
            SET total_points = COALESCE(total_points, 0.0) + ?,
                attempts_count = COALESCE(attempts_count, 0) + 1
            WHERE user_id = ?
            """,
            (score, user_id),
        )

    conn.commit()
    conn.close()
    return first_time, attempt_mode, percent, cert_code, ai_summary, level_tag, pace_tag


def _load_font(size: int, bold: bool = False):
    """Sertifikat rasmi uchun shrift yuklaydi."""
    candidates = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        "arialbd.ttf" if bold else "arial.ttf",
    ]
    for path in candidates:
        try:
            if os.path.exists(path):
                return ImageFont.truetype(path, size=size)
        except Exception:
            pass
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def generate_certificate_image(
    full_name: str,
    school: str,
    title_text: str,
    subject: str,
    score: float,
    max_score: float,
    percent: float,
    cert_code: str,
) -> bytes:
    """80%+ natija uchun QR kodli sertifikat rasmini yaratadi."""
    w, h = 1280, 860
    img = Image.new("RGB", (w, h), (248, 250, 252))
    draw = ImageDraw.Draw(img)

    draw.rectangle([24, 24, w - 24, h - 24], outline=(15, 52, 96), width=8)
    draw.rectangle([42, 42, w - 42, h - 42], outline=(201, 162, 39), width=3)
    draw.rectangle([42, 42, w - 42, 165], fill=(15, 52, 96))

    f_banner = _load_font(28, bold=True)
    f_cert_title = _load_font(46, bold=True)
    f_sub = _load_font(22, bold=False)
    f_name = _load_font(40, bold=True)
    f_info = _load_font(24, bold=False)
    f_small = _load_font(18, bold=False)

    draw.text((w // 2, 85), "KARMANA TUMANI TA'LIM SIFATINI OSHIRISH PLATFORMASI", fill=(255, 255, 255), font=f_banner, anchor="mm")
    draw.text((w // 2, 132), "RASMIY ELEKTRON SERTIFIKAT", fill=(250, 204, 21), font=f_sub, anchor="mm")

    draw.text((w // 2, 235), "SERTIFIKAT", fill=(15, 52, 96), font=f_cert_title, anchor="mm")
    draw.text((w // 2, 290), "Ushbu sertifikat bilan taqdirlanadi:", fill=(71, 85, 105), font=f_sub, anchor="mm")

    draw.text((w // 2, 355), full_name, fill=(15, 23, 42), font=f_name, anchor="mm")
    draw.line([260, 392, w - 260, 392], fill=(201, 162, 39), width=3)

    draw.text((w // 2, 445), f"Muassasa: {school}", fill=(30, 41, 59), font=f_info, anchor="mm")
    draw.text((w // 2, 490), f"Yo'nalish: {title_text} — {subject}", fill=(30, 41, 59), font=f_info, anchor="mm")
    draw.text(
        (w // 2, 540),
        f"Natija: {score:.1f} / {max_score:.1f} ball ({percent:.1f}%)",
        fill=(22, 101, 52),
        font=_load_font(28, bold=True),
        anchor="mm",
    )

    date_str = datetime.datetime.now().strftime("%Y-%m-%d")
    draw.text((110, 680), f"Sertifikat kodi: {cert_code}", fill=(15, 52, 96), font=_load_font(22, bold=True), anchor="lm")
    draw.text((110, 720), f"Berilgan sana: {date_str}", fill=(71, 85, 105), font=f_small, anchor="lm")
    draw.text((110, 755), "Karmana tumani ta'lim nazorati va metodik markazi", fill=(71, 85, 105), font=f_small, anchor="lm")

    qr = qrcode.QRCode(box_size=5, border=2)
    qr.add_data(f"KARMANA-CERT|{cert_code}|{full_name}|{school}|{subject}|{percent}%")
    qr.make(fit=True)
    qr_img = qr.make_image(fill_color="black", back_color="white").convert("RGB").resize((165, 165))
    img.paste(qr_img, (w - 255, 635))

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    return buf.getvalue()


def generate_excel_report() -> bytes:
    """1-33 maktablar reytingi, foydalanuvchilar va test natijalari bo'yicha Excel fayl yaratadi."""
    conn = get_conn()
    cur = conn.cursor()

    wb = openpyxl.Workbook()
    ws_schools = wb.active
    ws_schools.title = "1-33 Maktablar Reytingi"

    header_fill = PatternFill(start_color="0F3460", end_color="0F3460", fill_type="solid")
    header_font = Font(color="FFFFFF", bold=True, size=11)
    thin_side = Side(style="thin", color="CBD5E1")
    border = Border(left=thin_side, right=thin_side, top=thin_side, bottom=thin_side)

    school_headers = ["O'rin", "Maktab", "Foydalanuvchilar soni", "Test urinishlari", "Jami reyting balli", "O'rtacha ball"]
    ws_schools.append(school_headers)
    for cell in ws_schools[1]:
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")
        cell.border = border

    cur.execute("SELECT school, COUNT(*), COALESCE(SUM(attempts_count), 0), COALESCE(SUM(total_points), 0.0) FROM users GROUP BY school")
    stats_map = {r[0]: (r[1], r[2], round(float(r[3]), 2)) for r in cur.fetchall()}

    ranked_schools = []
    for s in SCHOOLS:
        u_cnt, a_cnt, pts = stats_map.get(s, (0, 0, 0.0))
        avg_pts = round(pts / u_cnt, 2) if u_cnt > 0 else 0.0
        ranked_schools.append((s, u_cnt, a_cnt, pts, avg_pts))

    ranked_schools.sort(key=lambda x: x[3], reverse=True)
    for idx, (s, u_cnt, a_cnt, pts, avg_pts) in enumerate(ranked_schools, start=1):
        row = [idx, s, u_cnt, a_cnt, pts, avg_pts]
        ws_schools.append(row)
        for col_idx in range(1, len(row) + 1):
            c = ws_schools.cell(row=idx + 1, column=col_idx)
            c.border = border
            c.alignment = Alignment(horizontal="center" if col_idx != 2 else "left", vertical="center")

    ws_users = wb.create_sheet(title="Foydalanuvchilar")
    u_headers = ["ID", "Ism-familiya", "Rol", "Maktab", "Asosiy fan", "Sinf", "Reyting ball", "Urinishlar"]
    ws_users.append(u_headers)
    for cell in ws_users[1]:
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")
        cell.border = border

    cur.execute(
        """
        SELECT user_id, full_name, role, school, subject, class_grade, total_points, attempts_count
        FROM users
        ORDER BY total_points DESC
        """
    )
    for r_idx, r in enumerate(cur.fetchall(), start=2):
        ws_users.append(list(r))
        for c_idx in range(1, len(r) + 1):
            cell = ws_users.cell(row=r_idx, column=c_idx)
            cell.border = border

    ws_res = wb.create_sheet(title="Test Natijalari")
    res_headers = [
        "Ism-familiya", "Rol", "Maktab", "Bo'lim", "Fan",
        "Rejim", "To'g'ri", "Jami savol", "Ball", "Maks ball", "Foiz (%)",
        "Sarflangan vaqt", "SI bahosi", "Sertifikat", "Sana"
    ]
    ws_res.append(res_headers)
    for cell in ws_res[1]:
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")
        cell.border = border

    cur.execute(
        """
        SELECT full_name, role, school, category, subject, attempt_mode,
               correct_count, total_questions, score, max_score, percent,
               duration_sec, ai_summary, cert_code, created_at
        FROM test_results
        ORDER BY id DESC
        """
    )
    for r_idx, r in enumerate(cur.fetchall(), start=2):
        row_vals = list(r)
        row_vals[11] = format_duration(int(row_vals[11] or 0))
        ws_res.append(row_vals)
        for c_idx in range(1, len(row_vals) + 1):
            cell = ws_res.cell(row=r_idx, column=c_idx)
            cell.border = border

    for ws in wb.worksheets:
        for col in ws.columns:
            max_len = max(len(str(cell.value or "")) for cell in col)
            ws.column_dimensions[col[0].column_letter].width = min(max(max_len + 4, 12), 42)

    conn.close()
    out = io.BytesIO()
    wb.save(out)
    out.seek(0)
    return out.getvalue()


class RegState(StatesGroup):
    waiting_role = State()
    waiting_school = State()
    waiting_subject = State()
    waiting_class = State()
    waiting_fullname = State()


class TestState(StatesGroup):
    active = State()


def _is_admin_user(user_id: int) -> bool:
    """Foydalanuvchi administrator ekanligini tekshiradi."""
    if SUPER_ADMIN_ID and int(user_id) == int(SUPER_ADMIN_ID):
        return True
    conn = get_conn()
    cur = conn.cursor()
    cur.execute("SELECT role FROM users WHERE user_id = ?", (user_id,))
    row = cur.fetchone()
    conn.close()
    return bool(row and row[0] == "admin")


def main_menu_keyboard(user_id: int) -> ReplyKeyboardMarkup:
    """Asosiy menyuni qaytaradi; O'qituvchi va Direktor tugmalari to'g'ridan-to'g'ri web platformani ochadi."""
    teacher_url = get_teacher_webapp_url()
    director_url = get_director_webapp_url()

    teacher_btn = (
        KeyboardButton(text="👨‍🏫 O'qituvchiman", web_app=WebAppInfo(url=teacher_url))
        if teacher_url.startswith("https://")
        else KeyboardButton(text="👨‍🏫 O'qituvchiman")
    )
    director_btn = (
        KeyboardButton(text="🏫 Maktab direktoriman", web_app=WebAppInfo(url=director_url))
        if director_url.startswith("https://")
        else KeyboardButton(text="🏫 Maktab direktoriman")
    )

    rows = [
        [KeyboardButton(text="🎓 O'quvchiman"), teacher_btn],
        [KeyboardButton(text="🏅 Fan olimpiadalari"), KeyboardButton(text="🏆 TOP-10 Liderlar")],
        [director_btn],
        [KeyboardButton(text="👤 Profilim"), KeyboardButton(text="🔄 Qayta ro'yxatdan o'tish")],
    ]
    if _is_admin_user(user_id):
        rows.append([KeyboardButton(text="🛡 Admin")])
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)


def admin_panel_keyboard() -> ReplyKeyboardMarkup:
    """Admin nazorat paneli klaviaturasini qaytaradi."""
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="📊 Barcha Statistika (Admin)"), KeyboardButton(text="🤖 SI Tahlil (Admin)")],
            [KeyboardButton(text="📊 Excel Hisobot (Admin)"), KeyboardButton(text="🏫 1-33 Maktablar Reytingi")],
            [KeyboardButton(text="⬅️ Asosiy menyu")],
        ],
        resize_keyboard=True,
    )


def student_menu_keyboard() -> ReplyKeyboardMarkup:
    """O'quvchi menyusini qaytaradi."""
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="🎯 Abituriyent shtabi (Blok test)")],
            [KeyboardButton(text="🏅 Fan olimpiadalari"), KeyboardButton(text="🏆 TOP-10 Liderlar")],
            [KeyboardButton(text="⬅️ Asosiy menyu")],
        ],
        resize_keyboard=True,
    )


def teacher_menu_keyboard() -> ReplyKeyboardMarkup:
    """O'qituvchi menyusini qaytaradi."""
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="📜 Attestatsiyaga tayyorlanamiz")],
            [KeyboardButton(text="📚 Malaka oshirish va Metodika testlari")],
            [KeyboardButton(text="🎯 O'z fanimdan DTM testlari")],
            [KeyboardButton(text="⬅️ Asosiy menyu")],
        ],
        resize_keyboard=True,
    )


def subjects_inline_keyboard(prefix: str) -> InlineKeyboardMarkup:
    """Fanlar ro'yxati uchun inline tugmalar yaratadi."""
    buttons = []
    for i in range(0, len(SUBJECTS), 2):
        row = [InlineKeyboardButton(text=SUBJECTS[i], callback_data=f"{prefix}:{i}")]
        if i + 1 < len(SUBJECTS):
            row.append(InlineKeyboardButton(text=SUBJECTS[i + 1], callback_data=f"{prefix}:{i + 1}"))
        buttons.append(row)
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def schools_inline_keyboard(prefix: str = "reg_sch") -> InlineKeyboardMarkup:
    """1-33 maktablar uchun inline tugmalar yaratadi."""
    buttons = []
    for i in range(0, len(SCHOOLS), 3):
        row = []
        for j in range(3):
            if i + j < len(SCHOOLS):
                idx = i + j
                row.append(InlineKeyboardButton(text=SCHOOLS[idx], callback_data=f"{prefix}:{idx}"))
        buttons.append(row)
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def _fetch_questions_with_fallback(cur, category: str, subject: str, limit: int):
    """Kerakli savollarni bazadan oladi, yetishmasa shu fan bo'yicha to'ldiradi."""
    cur.execute(
        """
        SELECT question_text, opt_a, opt_b, opt_c, opt_d, correct_opt, weight, time_sec, difficulty
        FROM questions WHERE category = ? AND subject = ?
        ORDER BY id ASC LIMIT ?
        """,
        (category, subject, limit),
    )
    rows = list(cur.fetchall())
    if len(rows) < limit:
        cur.execute(
            """
            SELECT question_text, opt_a, opt_b, opt_c, opt_d, correct_opt, weight, time_sec, difficulty
            FROM questions WHERE subject = ?
            ORDER BY id ASC LIMIT ?
            """,
            (subject, limit - len(rows)),
        )
        rows.extend(cur.fetchall())
    return rows[:limit]


def build_test_session(mode: str, subject: str):
    """Tanlangan rejim va fan bo'yicha test sessiyasini yaratadi."""
    conn = get_conn()
    cur = conn.cursor()
    questions = []
    title = ""
    category = mode

    if mode == "attestation":
        title = f"Attestatsiya testi — {subject}"
        subj_q = _fetch_questions_with_fallback(cur, "attestation_subject", subject, 40)
        ped_q = _fetch_questions_with_fallback(cur, "attestation_pedagogy", subject, 10)
        questions = subj_q + ped_q

    elif mode == "qualification":
        title = f"Malaka oshirish va Metodika — {subject}"
        q1 = _fetch_questions_with_fallback(cur, "qualification_subject", subject, 20)
        q2 = _fetch_questions_with_fallback(cur, "qualification_method", subject, 5)
        questions = q1 + q2

    elif mode == "teacher_dtm":
        title = f"DTM testi — {subject}"
        questions = _fetch_questions_with_fallback(cur, "teacher_dtm", subject, 30)

    elif mode == "abitur_block":
        title = f"Abituriyent blok testi — {subject}"
        others = [s for s in SUBJECTS if s != subject]
        main2 = others[0] if others else subject
        comp3 = others[1:4] if len(others) >= 4 else [subject, main2, subject]

        questions.extend(_fetch_questions_with_fallback(cur, "abitur_main", subject, 30))
        questions.extend(_fetch_questions_with_fallback(cur, "abitur_main", main2, 30))
        for c_subj in comp3:
            questions.extend(_fetch_questions_with_fallback(cur, "abitur_compulsory", c_subj, 10))

    elif mode == "olympiad":
        title = f"Fan olimpiadasi — {subject}"
        questions = _fetch_questions_with_fallback(cur, "olympiad", subject, 30)

    conn.close()
    max_score = round(sum(float(q[6]) for q in questions), 2)
    return {
        "title": title,
        "category": category,
        "subject": subject,
        "questions": questions,
        "index": 0,
        "correct_count": 0,
        "score": 0.0,
        "max_score": max_score,
        "started_at": time.time(),
        "skipped_indices": [],
        "pending_advance": False,
    }


def question_inline_keyboard(q_idx: int) -> InlineKeyboardMarkup:
    """Savolga javob berish, o'tkazish va yakunlash tugmalari."""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="A", callback_data=f"ans:{q_idx}:A"),
                InlineKeyboardButton(text="B", callback_data=f"ans:{q_idx}:B"),
                InlineKeyboardButton(text="C", callback_data=f"ans:{q_idx}:C"),
                InlineKeyboardButton(text="D", callback_data=f"ans:{q_idx}:D"),
            ],
            [InlineKeyboardButton(text="⏭ Savolni o'tkazish", callback_data=f"skip:{q_idx}")],
            [InlineKeyboardButton(text="🛑 Testni yakunlash", callback_data="finish_test")],
        ]
    )


def answered_question_keyboard(chosen: str, correct: str) -> InlineKeyboardMarkup:
    """Javob berilgach natija belgisi va 'Keyingi savol' tugmasini ko'rsatadi."""
    opts = ["A", "B", "C", "D"]
    row = []
    for opt in opts:
        if opt == correct:
            label = f"🟢 {opt}"
        elif opt == chosen and chosen != correct:
            label = f"🔴 {opt}"
        else:
            label = opt
        row.append(InlineKeyboardButton(text=label, callback_data="noop"))
    return InlineKeyboardMarkup(
        inline_keyboard=[
            row,
            [InlineKeyboardButton(text="➡️ Keyingi savol", callback_data="next_q")],
        ]
    )


def _format_question_body(
    q_text: str,
    opt_a: str,
    opt_b: str,
    opt_c: str,
    opt_d: str,
    chosen: str | None = None,
    correct: str | None = None,
) -> str:
    """Savol va variantlarni HTML ko'rinishda formatlaydi."""
    options = {"A": opt_a, "B": opt_b, "C": opt_c, "D": opt_d}
    formatted_lines = []
    for key in ("A", "B", "C", "D"):
        val = esc(options[key])
        if chosen is not None and correct is not None:
            if key == correct:
                formatted_lines.append(f"🟢 <b>{key}) {val}</b>")
            elif key == chosen and chosen != correct:
                formatted_lines.append(f"🔴 <s>{key}) {val}</s>")
            else:
                formatted_lines.append(f"{key}) {val}")
        else:
            formatted_lines.append(f"{key}) {val}")

    status_line = ""
    if chosen is not None and correct is not None:
        if chosen == correct:
            status_line = f"\n\n🟢 <b>To'g'ri javob ({esc(correct)})!</b>"
        else:
            status_line = f"\n\n🔴 <b>Xato javob!</b> Siz <b>{esc(chosen)}</b> ni tanladingiz. To'g'ri javob: 🟢 <b>{esc(correct)}</b>"

    return f"{esc(q_text)}\n\n" + "\n".join(formatted_lines) + status_line


async def send_next_question(target_message: Message, state: FSMContext, edit_existing: bool = False):
    """Navbatdagi savolni yuboradi yoki mavjud xabarda yangilaydi."""
    data = await state.get_data()
    session = data.get("session")
    if not session:
        return

    idx = session["index"]
    questions = session.get("questions", [])
    total = len(questions)

    if idx >= total:
        await finalize_test(target_message, state, bot_instance=target_message.bot)
        return

    q_text, opt_a, opt_b, opt_c, opt_d, _correct, weight, _time_sec, diff = questions[idx]
    skipped_note = " (⏭ O'tkazilgan savol)" if session.get("skipped_indices") and idx in session["skipped_indices"] else ""

    header = (
        f"📌 <b>{esc(session['title'])}</b>\n"
        f"❓ Savol: <b>{idx + 1} / {total}</b>{esc(skipped_note)} | ⭐ Ball: <b>{esc(weight)}</b>\n"
        f"📊 Daraja: <i>{esc(diff)}</i>\n\n"
    )
    body = header + _format_question_body(q_text, opt_a, opt_b, opt_c, opt_d)
    kb = question_inline_keyboard(idx)

    if edit_existing:
        try:
            await target_message.edit_text(body, reply_markup=kb, parse_mode="HTML")
            return
        except Exception:
            pass

    await target_message.answer(body, reply_markup=kb, parse_mode="HTML")


async def finalize_test(target_message: Message, state: FSMContext, bot_instance: Bot | None = None):
    """Testni yakunlaydi, natijani saqlaydi, SI tahlilini adminga yuboradi va sertifikat beradi."""
    data = await state.get_data()
    session = data.get("session")
    await state.clear()

    if not session:
        await target_message.answer("Test yakunlandi.")
        return

    chat_id = target_message.chat.id
    user = get_user(chat_id)
    full_name = user[1] if user else (target_message.chat.full_name or "Foydalanuvchi")
    role = user[2] if user else "oquvchi"
    school = user[3] if user else "1-maktab"

    correct_count = session["correct_count"]
    total_questions = len(session["questions"])
    score = round(float(session["score"]), 2)
    max_score = round(float(session["max_score"]), 2)
    started_at = float(session.get("started_at", time.time()))
    duration_sec = max(1, int(round(time.time() - started_at)))

    _first_time, attempt_mode, percent, cert_code, ai_summary, level_tag, pace_tag = record_test_result(
        user_id=chat_id,
        full_name=full_name,
        role=role,
        school=school,
        category=session["category"],
        subject=session["subject"],
        title=session["title"],
        correct_count=correct_count,
        total_questions=total_questions,
        score=score,
        max_score=max_score,
        duration_sec=duration_sec,
    )

    summary = (
        f"🏁 <b>{esc(session['title'])} yakunlandi!</b>\n\n"
        f"👤 Ism-familiya: <b>{esc(full_name)}</b>\n"
        f"🏫 Maktab: <b>{esc(school)}</b>\n"
        f"📌 Rejim: <b>{esc(attempt_mode)}</b>\n"
        f"⏱ Sarflangan vaqt: <b>{esc(format_duration(duration_sec))}</b>\n"
        f"✅ To'g'ri javoblar: <b>{correct_count} / {total_questions}</b>\n"
        f"⭐ To'plangan ball: <b>{score} / {max_score}</b> (<b>{percent}%</b>)\n\n"
        f"🤖 <b>SI xulosasi:</b> {esc(level_tag)}\n"
        f"⚡ <b>Sur'at tahlili:</b> {esc(pace_tag)}"
    )
    await target_message.answer(summary, parse_mode="HTML", reply_markup=main_menu_keyboard(chat_id))

    active_bot = bot_instance or target_message.bot
    if SUPER_ADMIN_ID and active_bot:
        try:
            admin_notice = (
                f"🆕 <b>Yangi test jarayoni tahlil qilindi:</b>\n\n"
                f"{ai_summary}\n"
                f"📌 Rejim: <b>{esc(attempt_mode)}</b>"
            )
            await active_bot.send_message(SUPER_ADMIN_ID, admin_notice, parse_mode="HTML")
        except Exception:
            pass

    if percent >= 80.0 and cert_code:
        cert_bytes = generate_certificate_image(
            full_name=full_name,
            school=school,
            title_text=session["title"],
            subject=session["subject"],
            score=score,
            max_score=max_score,
            percent=percent,
            cert_code=cert_code,
        )
        await target_message.answer_photo(
            photo=BufferedInputFile(cert_bytes, filename=f"sertifikat_{cert_code}.png"),
            caption=(
                f"🎉 Tabriklaymiz! Siz <b>{percent}%</b> natija bilan yuqori ko'rsatkichga erishdingiz.\n"
                f"📜 Sertifikat raqami: <code>{esc(cert_code)}</code>"
            ),
            parse_mode="HTML",
        )


dp = Dispatcher(storage=MemoryStorage())


async def _start_registration_flow(message: Message, state: FSMContext):
    """Yangi ro'yxatdan o'tish jarayonini boshlaydi."""
    await state.clear()
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="🎓 O'quvchi", callback_data="reg_role:oquvchi")],
            [InlineKeyboardButton(text="👨‍🏫 O'qituvchi", callback_data="reg_role:oqituvchi")],
            [InlineKeyboardButton(text="🏫 Maktab direktori", callback_data="reg_role:direktor")],
        ]
    )
    await state.set_state(RegState.waiting_role)
    await message.answer(
        "🇺🇿 <b>Karmana tumani ta'lim sifatini oshirish platformasi</b>\n\n"
        "Ro'yxatdan o'tish uchun avval rolingizni tanlang:",
        parse_mode="HTML",
        reply_markup=kb,
    )


@dp.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext):
    """Botni ishga tushiradi va ro'yxatdan o'tish yoki menyuni ochadi."""
    await state.clear()
    uid = message.from_user.id
    user = get_user(uid)

    if _is_admin_user(uid):
        name_txt = user[1] if user else (message.from_user.full_name or "Administrator")
        school_txt = user[3] if user else "Tuman ta'lim bo'limi"
        await message.answer(
            f"👑 <b>Assalomu alaykum, Administrator ({esc(name_txt)})!</b>\n"
            f"🏫 Muassasa: <b>{esc(school_txt)}</b>\n"
            f"Asosiy menyuda <b>🛡 Admin</b> tugmasi faol.",
            parse_mode="HTML",
            reply_markup=main_menu_keyboard(uid),
        )
        return

    if user:
        await message.answer(
            f"Assalomu alaykum, <b>{esc(user[1])}</b> ({esc(user[3])})!\n"
            f"Karmana tumani ta'lim platformasiga xush kelibsiz.",
            parse_mode="HTML",
            reply_markup=main_menu_keyboard(uid),
        )
        return

    await _start_registration_flow(message, state)


@dp.message(F.text == "🔄 Qayta ro'yxatdan o'tish")
async def re_register_handler(message: Message, state: FSMContext):
    """Foydalanuvchi profil ma'lumotlarini qayta kiritishi uchun."""
    await _start_registration_flow(message, state)


@dp.message(Command("admin"))
async def cmd_admin(message: Message):
    """/admin buyrug'i orqali admin huquqini tekshiradi va panelni ochadi."""
    uid = message.from_user.id
    if not _is_admin_user(uid):
        await message.answer(
            "⛔ Ushbu bo'lim faqat administrator uchun.",
            parse_mode="HTML",
            reply_markup=main_menu_keyboard(uid),
        )
        return
    await open_admin_panel(message)


@dp.message(F.text.casefold() == "admin")
async def text_admin_command(message: Message):
    """Matn ko'rinishidagi 'Admin' buyrug'ini qayta ishlaydi."""
    await cmd_admin(message)


@dp.callback_query(F.data.startswith("reg_role:"))
async def reg_role_chosen(callback: CallbackQuery, state: FSMContext):
    """Ro'yxatdan o'tishda rol tanlashni FSM holatidan qat'i nazar ishlatadi."""
    role = callback.data.split(":", 1)[1]
    await state.update_data(role=role)
    await state.set_state(RegState.waiting_school)
    await callback.message.edit_text(
        "🏫 1–33 maktablardan o'zingizga tegishlisini tanlang:",
        reply_markup=schools_inline_keyboard("reg_sch"),
    )
    await callback.answer()


@dp.callback_query(F.data.startswith("reg_sch:"))
async def reg_school_chosen(callback: CallbackQuery, state: FSMContext):
    """Ro'yxatdan o'tishda maktab tanlashni boshqaradi."""
    idx = int(callback.data.split(":", 1)[1])
    school = SCHOOLS[idx]
    data = await state.get_data()
    if "role" not in data:
        await state.update_data(role="oquvchi")
    await state.update_data(school=school)
    await state.set_state(RegState.waiting_subject)
    await callback.message.edit_text(
        f"Tanlangan maktab: <b>{esc(school)}</b>\n📚 Asosiy faningizni tanlang:",
        parse_mode="HTML",
        reply_markup=subjects_inline_keyboard("reg_subj"),
    )
    await callback.answer()


@dp.callback_query(F.data.startswith("reg_subj:"))
async def reg_subject_chosen(callback: CallbackQuery, state: FSMContext):
    """Ro'yxatdan o'tishda fan tanlashni boshqaradi."""
    idx = int(callback.data.split(":", 1)[1])
    subject = SUBJECTS[idx]
    await state.update_data(subject=subject)
    data = await state.get_data()

    if data.get("role", "oquvchi") == "oquvchi":
        await state.set_state(RegState.waiting_class)
        await callback.message.edit_text("🎒 Sinfingizni kiriting (masalan: 11-A yoki 9-B):")
    else:
        await state.update_data(class_grade="-")
        await state.set_state(RegState.waiting_fullname)
        await callback.message.edit_text("✍️ Ism-familiyangizni to'liq kiriting (masalan: Azizbek Karimov):")
    await callback.answer()


@dp.message(RegState.waiting_class)
async def reg_class_entered(message: Message, state: FSMContext):
    await state.update_data(class_grade=message.text.strip())
    await state.set_state(RegState.waiting_fullname)
    await message.answer("✍️ Ism-familiyangizni to'liq kiriting (masalan: Madina Rustamova):")


@dp.message(RegState.waiting_fullname)
async def reg_fullname_entered(message: Message, state: FSMContext):
    full_name = message.text.strip()
    if len(full_name) < 3:
        await message.answer("Iltimos, ism-familiyangizni to'liq kiriting:")
        return

    data = await state.get_data()
    role = data.get("role", "oquvchi")
    if SUPER_ADMIN_ID and int(message.from_user.id) == int(SUPER_ADMIN_ID):
        role = "admin"
    school = data.get("school", "1-maktab")
    subject = data.get("subject", "Matematika")
    class_grade = data.get("class_grade", "-")

    upsert_user(message.from_user.id, full_name, role, school, subject, class_grade)
    await state.clear()

    await message.answer(
        f"✅ Ro'yxatdan o'tdingiz!\n\n"
        f"👤 Ism-familiya: <b>{esc(full_name)}</b>\n"
        f"🏫 Maktab: <b>{esc(school)}</b>\n"
        f"📚 Fan: <b>{esc(subject)}</b>",
        parse_mode="HTML",
        reply_markup=main_menu_keyboard(message.from_user.id),
    )


@dp.message(F.text == "⬅️ Asosiy menyu")
async def back_to_main(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("Asosiy menyu:", reply_markup=main_menu_keyboard(message.from_user.id))


@dp.message(F.text == "👨‍🏫 O'qituvchiman")
async def open_teacher_menu(message: Message, state: FSMContext):
    await state.clear()
    teacher_url = get_teacher_webapp_url()
    if teacher_url.startswith("https://"):
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="🌐 Pedagoglar attestatsiyasi platformasini ochish", web_app=WebAppInfo(url=teacher_url))]
            ]
        )
        await message.answer(
            "👨‍🏫 <b>Pedagoglar attestatsiyasi va sertifikat web platformasi</b>\n"
            "Quyidagi tugmani bosib platformani oching:",
            parse_mode="HTML",
            reply_markup=kb,
        )
        return
    await message.answer(
        "👨‍🏫 <b>O'qituvchilar bo'limi</b>\n"
        "Web platformani to'g'ridan-to'g'ri ochish uchun <code>TEACHER_WEBAPP_URL</code> yoki <code>RENDER_EXTERNAL_URL</code> (https://...) sozlang.\n\n"
        "Hozircha ichki test bo'limlari:",
        parse_mode="HTML",
        reply_markup=teacher_menu_keyboard(),
    )


@dp.message(F.text == "📜 Attestatsiyaga tayyorlanamiz")
async def choose_attestation_subject(message: Message):
    await message.answer(
        "📜 <b>Attestatsiyaga tayyorlanamiz</b>\n"
        "Fanni tanlang:",
        parse_mode="HTML",
        reply_markup=subjects_inline_keyboard("start_att"),
    )


@dp.message(F.text == "📚 Malaka oshirish va Metodika testlari")
async def choose_qual_subject(message: Message):
    await message.answer(
        "📚 <b>Malaka oshirish va Metodika testlari</b>\n"
        "Fanni tanlang:",
        parse_mode="HTML",
        reply_markup=subjects_inline_keyboard("start_qual"),
    )


@dp.message(F.text == "🎯 O'z fanimdan DTM testlari")
async def choose_teacher_dtm_subject(message: Message):
    await message.answer(
        "🎯 <b>O'z fanimdan DTM testlari</b>\n"
        "Fanni tanlang:",
        parse_mode="HTML",
        reply_markup=subjects_inline_keyboard("start_tdtm"),
    )


@dp.message(F.text == "🎓 O'quvchiman")
async def open_student_menu(message: Message, state: FSMContext):
    await state.clear()
    await message.answer(
        "🎓 <b>O'quvchilar bo'limi</b>\n"
        "Kerakli bo'limni tanlang:",
        parse_mode="HTML",
        reply_markup=student_menu_keyboard(),
    )


@dp.message(F.text == "🎯 Abituriyent shtabi (Blok test)")
async def choose_abitur_subject(message: Message):
    await message.answer(
        "🎯 <b>Abituriyent blok testi</b>\n"
        "Asosiy faningizni tanlang:",
        parse_mode="HTML",
        reply_markup=subjects_inline_keyboard("start_ab"),
    )


@dp.message(F.text == "🏅 Fan olimpiadalari")
async def choose_olympiad_subject(message: Message):
    await message.answer(
        "🏅 <b>Fan olimpiadalari</b>\n"
        "Fanni tanlang:",
        parse_mode="HTML",
        reply_markup=subjects_inline_keyboard("start_oly"),
    )


@dp.callback_query(F.data.regexp(r"^start_(att|qual|tdtm|ab|oly):\d+$"))
async def start_test_callback(callback: CallbackQuery, state: FSMContext):
    prefix, idx_str = callback.data.split(":", 1)
    subj = SUBJECTS[int(idx_str)]
    mode_map = {
        "start_att": "attestation",
        "start_qual": "qualification",
        "start_tdtm": "teacher_dtm",
        "start_ab": "abitur_block",
        "start_oly": "olympiad",
    }
    mode = mode_map[prefix]
    session = build_test_session(mode, subj)
    await state.set_state(TestState.active)
    await state.update_data(session=session)
    await callback.answer("Test boshlandi.")
    await send_next_question(callback.message, state, edit_existing=True)


@dp.callback_query(F.data.regexp(r"^ans:\d+:[ABCD]$"))
async def answer_question_callback(callback: CallbackQuery, state: FSMContext):
    """Javobni qayd etadi, holatni darhol ko'rsatadi va 'Keyingi savol' tugmasini beradi."""
    _, q_idx_str, chosen = callback.data.split(":")
    q_idx = int(q_idx_str)

    data = await state.get_data()
    session = data.get("session")
    if not session:
        await callback.answer("Test sessiyasi topilmadi. Qaytadan boshlang.", show_alert=True)
        return
    if q_idx != session["index"]:
        await callback.answer("Bu savol yakunlangan.", show_alert=False)
        return

    q = session["questions"][q_idx]
    q_text, opt_a, opt_b, opt_c, opt_d, correct, weight, _time_sec, diff = q
    weight = float(weight)

    if chosen == correct:
        session["correct_count"] += 1
        session["score"] = round(session["score"] + weight, 2)
        fb = "🟢 To'g'ri!"
    else:
        fb = f"🔴 Xato! To'g'ri javob: {correct}"

    skipped = set(session.get("skipped_indices", []))
    skipped.discard(q_idx)
    session["skipped_indices"] = list(skipped)
    session["pending_advance"] = True

    await callback.answer(fb, show_alert=False)
    await state.set_state(TestState.active)
    await state.update_data(session=session)

    header = (
        f"📌 <b>{esc(session['title'])}</b>\n"
        f"❓ Savol: <b>{q_idx + 1} / {len(session['questions'])}</b> | ⭐ Ball: <b>{esc(weight)}</b>\n"
        f"📊 Daraja: <i>{esc(diff)}</i>\n\n"
    )
    updated_body = header + _format_question_body(
        q_text, opt_a, opt_b, opt_c, opt_d, chosen=chosen, correct=correct
    )
    try:
        await callback.message.edit_text(
            updated_body,
            reply_markup=answered_question_keyboard(chosen=chosen, correct=correct),
            parse_mode="HTML",
        )
    except Exception:
        pass


@dp.callback_query(F.data.regexp(r"^skip:\d+$"))
async def skip_question_callback(callback: CallbackQuery, state: FSMContext):
    """Javobsiz o'tkazilgan savolni test oxiriga ko'chiradi va keyingisiga o'tadi."""
    _, q_idx_str = callback.data.split(":")
    q_idx = int(q_idx_str)

    data = await state.get_data()
    session = data.get("session")
    if not session:
        await callback.answer("Test sessiyasi topilmadi.", show_alert=True)
        return
    if q_idx != session["index"]:
        await callback.answer("Bu savol allaqachon o'tilgan.", show_alert=False)
        return

    questions = list(session.get("questions", []))
    current_q = questions.pop(q_idx)
    questions.append(current_q)

    new_skipped = set()
    for s_i in session.get("skipped_indices", []):
        if s_i < q_idx:
            new_skipped.add(s_i)
        elif s_i > q_idx:
            new_skipped.add(s_i - 1)
    new_skipped.add(len(questions) - 1)

    session["questions"] = questions
    session["skipped_indices"] = list(new_skipped)
    session["pending_advance"] = False

    await callback.answer("⏭ Savol o'tkazildi.", show_alert=False)
    await state.set_state(TestState.active)
    await state.update_data(session=session)
    await send_next_question(callback.message, state, edit_existing=True)


@dp.callback_query(F.data == "next_q")
async def next_question_callback(callback: CallbackQuery, state: FSMContext):
    """'Keyingi savol' tugmasi bosilganda kutishlarsiz darhol keyingi savolga o'tadi."""
    await callback.answer()

    data = await state.get_data()
    session = data.get("session")
    if not session:
        return

    questions = session.get("questions", [])
    total = len(questions)

    if session.get("pending_advance"):
        session["index"] = min(session.get("index", 0) + 1, total)
        session["pending_advance"] = False
        await state.update_data(session=session)

    idx = session["index"]
    if idx >= total:
        await finalize_test(callback.message, state, bot_instance=callback.bot)
        return

    q_text, opt_a, opt_b, opt_c, opt_d, _correct, weight, _time_sec, diff = questions[idx]
    skipped_note = " (⏭ O'tkazilgan savol)" if session.get("skipped_indices") and idx in session["skipped_indices"] else ""
    body = (
        f"📌 <b>{esc(session['title'])}</b>\n"
        f"❓ Savol: <b>{idx + 1} / {total}</b>{esc(skipped_note)} | ⭐ Ball: <b>{esc(weight)}</b>\n"
        f"📊 Daraja: <i>{esc(diff)}</i>\n\n"
    ) + _format_question_body(q_text, opt_a, opt_b, opt_c, opt_d)

    try:
        await callback.message.edit_text(body, reply_markup=question_inline_keyboard(idx), parse_mode="HTML")
    except Exception:
        await callback.message.answer(body, reply_markup=question_inline_keyboard(idx), parse_mode="HTML")


@dp.callback_query(F.data == "noop")
async def noop_callback(callback: CallbackQuery):
    await callback.answer("Ushbu savolga javob berilgan.", show_alert=False)


@dp.callback_query(F.data == "finish_test")
async def finish_test_callback(callback: CallbackQuery, state: FSMContext):
    await callback.answer("Test yakunlanmoqda.")
    await finalize_test(callback.message, state, bot_instance=callback.bot)


@dp.message(F.text == "🏆 TOP-10 Liderlar")
async def top_10_leaders(message: Message):
    conn = get_conn()
    cur = conn.cursor()

    cur.execute(
        """
        SELECT full_name, school, subject, total_points
        FROM users WHERE role = 'oquvchi'
        ORDER BY total_points DESC LIMIT 10
        """
    )
    students = cur.fetchall()

    cur.execute(
        """
        SELECT full_name, school, subject, total_points
        FROM users WHERE role = 'oqituvchi'
        ORDER BY total_points DESC LIMIT 10
        """
    )
    teachers = cur.fetchall()
    conn.close()

    s_lines = ["🎓 <b>TOP-10 O'quvchilar:</b>"]
    if not students:
        s_lines.append("Hali natijalar yo'q.")
    else:
        for i, (name, sch, subj, pts) in enumerate(students, start=1):
            s_lines.append(f"{i}. <b>{esc(name)}</b> ({esc(sch)}, {esc(subj)}) — <b>{pts}</b> ball")

    t_lines = ["\n👨‍🏫 <b>TOP-10 O'qituvchilar:</b>"]
    if not teachers:
        t_lines.append("Hali natijalar yo'q.")
    else:
        for i, (name, sch, subj, pts) in enumerate(teachers, start=1):
            t_lines.append(f"{i}. <b>{esc(name)}</b> ({esc(sch)}, {esc(subj)}) — <b>{pts}</b> ball")

    await message.answer("\n".join(s_lines + t_lines), parse_mode="HTML")


@dp.message(F.text == "🏫 Maktab direktoriman")
async def director_panel(message: Message):
    director_url = get_director_webapp_url()
    if director_url.startswith("https://"):
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="🌐 Maktab rahbari web platformasini ochish", web_app=WebAppInfo(url=director_url))]
            ]
        )
        await message.answer(
            "🏫 <b>Maktab rahbarlari web platformasi</b>\n"
            "Quyidagi tugmani bosib platformani oching:",
            parse_mode="HTML",
            reply_markup=kb,
        )
        return
    user = get_user(message.from_user.id)
    school = user[3] if user else "1-maktab"

    conn = get_conn()
    cur = conn.cursor()
    cur.execute("SELECT COUNT(*), COALESCE(SUM(total_points), 0.0) FROM users WHERE school = ?", (school,))
    u_cnt, s_pts = cur.fetchone()
    cur.execute(
        """
        SELECT full_name, role, subject, score, percent, created_at
        FROM test_results WHERE school = ?
        ORDER BY id DESC LIMIT 10
        """,
        (school,),
    )
    recent = cur.fetchall()
    conn.close()

    lines = [
        f"🏫 <b>{esc(school)} — Direktor nazorat paneli</b>",
        f"👥 Ro'yxatdan o'tganlar: <b>{u_cnt}</b> | Jami reyting balli: <b>{round(float(s_pts), 2)}</b>\n",
        "<b>So'nggi test natijalari:</b>",
    ]
    if not recent:
        lines.append("Hali test topshirilmagan.")
    else:
        for name, role, subj, sc, pct, dt in recent:
            lines.append(f"• {esc(name)} ({esc(role)}, {esc(subj)}) — <b>{sc}</b> ball ({pct}%) | <i>{esc(dt[:10])}</i>")

    await message.answer("\n".join(lines), parse_mode="HTML")


@dp.message(F.text == "🏫 1-33 Maktablar Reytingi")
async def schools_rating_list(message: Message):
    conn = get_conn()
    cur = conn.cursor()
    cur.execute("SELECT school, COALESCE(SUM(total_points), 0.0) FROM users GROUP BY school")
    pts_map = {r[0]: round(float(r[1]), 2) for r in cur.fetchall()}
    conn.close()

    ranked = sorted(((s, pts_map.get(s, 0.0)) for s in SCHOOLS), key=lambda x: x[1], reverse=True)
    lines = ["🏫 <b>Karmana tumani 1–33 maktablar reytingi:</b>\n"]
    for idx, (s, pts) in enumerate(ranked, start=1):
        lines.append(f"{idx}. <b>{esc(s)}</b> — <b>{pts}</b> ball")

    await message.answer("\n".join(lines), parse_mode="HTML")


def _is_admin(message: Message) -> bool:
    return _is_admin_user(message.from_user.id)


@dp.message(F.text == "🛡 Admin")
async def open_admin_panel(message: Message):
    if not _is_admin(message):
        await message.answer("⛔ Ushbu bo'lim faqat administrator uchun.")
        return

    stats_text = build_full_admin_statistics()
    await message.answer(stats_text, parse_mode="HTML", reply_markup=admin_panel_keyboard())


@dp.message(F.text == "📊 Barcha Statistika (Admin)")
async def admin_all_statistics(message: Message):
    if not _is_admin(message):
        await message.answer("⛔ Ushbu bo'lim faqat administrator uchun.")
        return

    stats_text = build_full_admin_statistics()
    await message.answer(stats_text, parse_mode="HTML", reply_markup=admin_panel_keyboard())


@dp.message(F.text == "📊 Excel Hisobot (Admin)")
async def admin_excel_report(message: Message):
    if not _is_admin(message):
        await message.answer("⛔ Ushbu bo'lim faqat administrator uchun.")
        return

    await message.answer("⏳ Excel hisobot tayyorlanmoqda...")
    excel_bytes = generate_excel_report()
    fname = f"karmana_hisobot_{datetime.datetime.now().strftime('%Y%m%d_%H%M')}.xlsx"
    await message.answer_document(
        document=BufferedInputFile(excel_bytes, filename=fname),
        caption="📊 1–33 maktablar reytingi, foydalanuvchilar va test natijalari hisoboti.",
    )


@dp.message(F.text == "🤖 SI Tahlil (Admin)")
async def admin_ai_report(message: Message):
    if not _is_admin(message):
        await message.answer("⛔ Ushbu bo'lim faqat administrator uchun.")
        return

    report_text = build_ai_admin_report(limit=12)
    await message.answer(report_text, parse_mode="HTML", reply_markup=admin_panel_keyboard())


@dp.message(F.text == "👤 Profilim")
async def my_profile(message: Message):
    user = get_user(message.from_user.id)
    if not user:
        await message.answer("Siz hali ro'yxatdan o'tmagansiz. /start bosing.")
        return

    _uid, name, role, school, subject, grade, total_pts, att_cnt, created = user
    await message.answer(
        f"👤 <b>Shaxsiy profil</b>\n\n"
        f"• Ism-familiya: <b>{esc(name)}</b>\n"
        f"• Rol: <b>{esc(role)}</b>\n"
        f"• Maktab: <b>{esc(school)}</b>\n"
        f"• Asosiy fan: <b>{esc(subject)}</b>\n"
        f"• Sinf: <b>{esc(grade)}</b>\n"
        f"• Reyting bali: <b>{total_pts}</b>\n"
        f"• Reytingga yozilgan urinishlar: <b>{att_cnt}</b>\n"
        f"• Ro'yxatdan o'tgan sana: <i>{esc(created[:10])}</i>",
        parse_mode="HTML",
        reply_markup=main_menu_keyboard(message.from_user.id),
    )




@dp.message()
async def fallback_handler(message: Message, state: FSMContext):
    """Noma'lum xabar yuborilganda foydalanuvchiga menyuni ko'rsatadi."""
    current_state = await state.get_state()
    if current_state is None:
        uid = message.from_user.id
        user = get_user(uid)
        if not user and not _is_admin_user(uid):
            await _start_registration_flow(message, state)
        else:
            await message.answer(
                "Quyidagi menyudan kerakli bo'limni tanlang:",
                reply_markup=main_menu_keyboard(uid),
            )


async def main():
    """24/7 rejimda bazani tayyorlaydi, HTTP keep-alive va Telegram pollingni uzluksiz yuritadi."""
    init_db()
    start_keep_alive_server()

    bot = Bot(token=BOT_TOKEN)
    try:
        while True:
            try:
                print("⏳ Telegram serveri tekshirilmoqda...", flush=True)
                me = await bot.get_me()
                await bot.delete_webhook(drop_pending_updates=False)
                print(
                    f"✅ Bot 24/7 rejimda ishga tushdi: @{me.username} (ID: {me.id}) | ADMIN_ID: {SUPER_ADMIN_ID}",
                    flush=True,
                )

                await dp.start_polling(
                    bot,
                    handle_signals=False,
                    polling_timeout=25,
                    allowed_updates=["message", "callback_query"],
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                err_name = type(exc).__name__
                err_msg = str(exc)
                if "Conflict" in err_name or "getUpdates" in err_msg:
                    print(
                        "⚠️ Eski ulanish bilan to'qnashuv (Conflict). 5 soniyada qayta ulaniladi...",
                        flush=True,
                    )
                    await asyncio.sleep(5)
                else:
                    print(
                        f"⚠️ Ulanish uzildi ({err_name}): {err_msg} — 5 soniyada avtomatik qayta ishga tushadi...",
                        flush=True,
                    )
                    await asyncio.sleep(5)
    finally:
        try:
            await bot.session.close()
        except Exception:
            pass


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
    
