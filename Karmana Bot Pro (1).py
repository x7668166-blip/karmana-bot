import asyncio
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
INDEX_HTML_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "index.html")
PORTAL_HTML_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "portal.html")
TEACHER_HTML_PATH = os.path.join(BASE_DIR, "teacher_platform.html")
DIRECTOR_HTML_PATH = os.path.join(BASE_DIR, "director_platform.html")
INTL_HTML_PATH = os.path.join(BASE_DIR, "intl.html")
MONITORING_HTML_PATH = os.path.join(BASE_DIR, "monitoring.html")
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


def get_attestation_data() -> dict:
    """2026-yil bahorgi attestatsiya va 86+ ball olgan o'qituvchilar ma'lumotlarini qaytaradi."""
    if os.path.exists(ATTESTATION_DATA_PATH):
        try:
            with open(ATTESTATION_DATA_PATH, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return EMBEDDED_ATTESTATION_DATA


def get_portal_webapp_url() -> str:
    """Karmana tumani ta'lim sifatini oshirish portali web URL ni muhit o'zgaruvchisidan oladi."""
    custom = os.environ.get("PORTAL_WEBAPP_URL", "").strip()
    if custom:
        return custom
    base_url = os.environ.get("WEBAPP_BASE_URL", "").strip().rstrip("/")
    if base_url:
        return f"{base_url}/portal"
    render_url = os.environ.get("RENDER_EXTERNAL_URL", "").strip().rstrip("/")
    if render_url:
        return f"{render_url}/portal"
    return ""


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



def _build_tg_link(user_id, tg_username: str = "") -> str:
    uname = str(tg_username or "").strip().lstrip("@")
    if uname and all(ch.isalnum() or ch == "_" for ch in uname):
        return f"https://t.me/{uname}"
    try:
        uid = int(user_id or 0)
        if uid > 0:
            return f"tg://user?id={uid}"
    except Exception:
        pass
    return ""

def _is_valid_full_name(full_name: str) -> bool:
    import re as _re
    s = str(full_name or "").strip()
    if len(s) < 5:
        return False
    # Reject digits, emojis, or suspicious punctuation/symbols
    if _re.search(r"[0-9!@#$%^&*+=<>?/\\|{}\[\]~`_:;,.]", s):
        return False
    # Allow Latin, Cyrillic, Uzbek apostrophes, hyphens, spaces
    if not _re.match(r"^[A-Za-zА-Яа-яЁёЎўҚқҒғҲҳ'‘’ʻʼ\-\s]+$", s):
        return False
    words = [w for w in s.split() if len(w.replace("'", "").replace("‘", "").replace("’", "").replace("-", "")) >= 2]
    if len(words) < 2:
        return False
    # Reject repeated-character or keyboard-mash/junk words
    junk = {"test", "salom", "admin", "user", "qwerty", "asdf", "zxcv", "nimadir", "none", "null", "xxx", "aaa", "bbb", "abc", "ism", "familiya", "anonim", "student"}
    low_words = [w.lower() for w in words]
    if any(w in junk for w in low_words):
        return False
    for w in low_words:
        if len(set(w)) <= 1:
            return False
    return True

def _display_name_for_admin(user_id, full_name: str, tg_username: str = "") -> str:
    if _is_valid_full_name(full_name):
        return str(full_name).strip()
    link = _build_tg_link(user_id, tg_username)
    return link if link else str(full_name or "").strip()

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


def _query_leaderboard() -> dict:
    """TOP-10 o'quvchilar, TOP-10 o'qituvchilar va 1-33 maktablar reytingini qaytaradi."""
    conn = get_conn()
    cur = conn.cursor()
    cur.execute(
        """
        SELECT full_name, school, subject, ROUND(COALESCE(total_points, 0), 2) AS pts
        FROM users
        WHERE role = 'oquvchi'
        ORDER BY pts DESC, attempts_count DESC, id ASC
        LIMIT 10
        """
    )
    students = [
        {"full_name": r[0] or "Noma'lum", "school": r[1] or "-", "subject": r[2] or "-", "total_points": float(r[3] or 0)}
        for r in cur.fetchall()
    ]
    cur.execute(
        """
        SELECT full_name, school, subject, ROUND(COALESCE(total_points, 0), 2) AS pts
        FROM users
        WHERE role = 'oqituvchi'
        ORDER BY pts DESC, attempts_count DESC, id ASC
        LIMIT 10
        """
    )
    teachers = [
        {"full_name": r[0] or "Noma'lum", "school": r[1] or "-", "subject": r[2] or "-", "total_points": float(r[3] or 0)}
        for r in cur.fetchall()
    ]
    cur.execute(
        """
        SELECT school, COUNT(*) AS cnt, ROUND(SUM(COALESCE(total_points, 0)), 2) AS pts
        FROM users
        WHERE school IS NOT NULL AND school != ''
        GROUP BY school
        ORDER BY pts DESC, cnt DESC
        LIMIT 33
        """
    )
    schools = [
        {"school": r[0], "users_count": int(r[1] or 0), "total_points": float(r[2] or 0)}
        for r in cur.fetchall()
    ]
    conn.close()
    return {"ok": True, "students": students, "teachers": teachers, "schools": schools}



_NC_EXPORT_CACHE = {}

def _ascii_pdf_safe(text: str) -> str:
    rep = {
        "o‘": "o'", "o'": "o'", "O‘": "O'", "O'": "O'",
        "g‘": "g'", "g'": "g'", "G‘": "G'", "G'": "G'",
        "‘": "'", "’": "'", "ʻ": "'", "ʼ": "'",
        "—": "-", "–": "-", "•": "*", "θ": "theta",
        "≥": ">=", "≤": "<=", "×": "x", "π": "pi",
        "Δ": "d", "№": "No.", "✓": "OK", "✅": "OK", "❌": "X", "½": "0.5",
    }
    s = str(text or "")
    for k, v in rep.items():
        s = s.replace(k, v)
    out = []
    for ch in s:
        if 32 <= ord(ch) <= 126:
            out.append(ch)
        else:
            out.append(" ")
    return "".join(out)

def _pdf_esc(text: str) -> str:
    return _ascii_pdf_safe(text).replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

def _build_nc_pdf_bytes(data: dict) -> bytes:
    """Zero-dependency pure-Python PDF 1.4 generator for Milliy sertifikat Rasch report."""
    lines_all = []
    subj = _ascii_pdf_safe(data.get("subj", "Fan"))
    name = _ascii_pdf_safe(data.get("studentName", "O'quvchi"))
    school = _ascii_pdf_safe(data.get("school", "Karmana"))
    grade = _ascii_pdf_safe(data.get("grade", "-"))
    t_score = data.get("tScore", 0)
    theta = data.get("theta", 0)
    pct = data.get("pct", 0)
    dur = int(data.get("durSec", 0) or 0)
    dur_s = f"{dur//60} daq {dur%60} son"
    lines_all.append(("H1", "MILLIY SERTIFIKAT MOCK - RASCH NATIJA HISOBOTI"))
    lines_all.append(("SUB", f"O'quvchi: {name} | Maktab: {school}"))
    lines_all.append(("SUB", f"Fan: {subj} | Sana: {datetime.now().strftime('%Y-%m-%d %H:%M')}"))
    lines_all.append(("SEP", ""))
    lines_all.append(("KPI", f"Daraja: {grade}   |   Rasch T-ball: {t_score}   |   Qobiliyat (theta): {theta}"))
    lines_all.append(("KPI", f"Umumiy foiz: {pct}%   |   Sarflangan vaqt: {dur_s}"))
    lines_all.append(("KPI", f"Yopiq: {data.get('cOk',0)}/{data.get('nClosed',32)}   |   Moslashtirish: {data.get('mOk',0)}/{data.get('nMatch',3)}   |   Ochiq: {data.get('oOk',0)}/{data.get('nOpen',10)}"))
    lines_all.append(("SEP", ""))
    lines_all.append(("TH", "No.  Turi           Qiyinlik(b)  Ajrata olish(a)  Ball(u)  Holat"))
    for it in (data.get("items") or []):
        num = str(it.get("num", "")).ljust(4)
        kind = _ascii_pdf_safe(it.get("kind", "")).ljust(14)
        b_val = it.get("logitB", 0)
        b_str = str(b_val).ljust(12)
        a_str = str(it.get("discrim", 1)).ljust(16)
        u_str = str(it.get("u", 0)).ljust(8)
        st = "Ko'rib chiqilsin" if (float(b_val) > 1.8 or float(b_val) < -1.1) else "Optimal"
        lines_all.append(("TR", f"{num} {kind} {b_str} {a_str} {u_str} {st}"))

    # Paginate (46 lines per page)
    per_page = 46
    pages = [lines_all[i:i+per_page] for i in range(0, len(lines_all), per_page)] or [lines_all]
    objects = []
    # Obj 1: Catalog, Obj 2: Pages (placeholder), Obj 3: Font Helvetica, Obj 4: Font Courier
    objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objects.append(b"")  # filled after page ids known
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier >>")

    page_ids = []
    for pg_lines in pages:
        stream_cmds = ["q"]
        y = 800
        for kind, txt in pg_lines:
            safe = _pdf_esc(txt)
            if kind == "H1":
                stream_cmds.append(f"0.06 0.16 0.30 rg 42 {y-4} 511 26 re f")
                stream_cmds.append(f"1 1 1 rg BT /F1 13 Tf 52 {y+4} Td ({safe}) Tj ET")
                y -= 32
            elif kind == "SUB":
                stream_cmds.append(f"0.18 0.25 0.35 rg BT /F1 10.5 Tf 46 {y} Td ({safe}) Tj ET")
                y -= 16
            elif kind == "KPI":
                stream_cmds.append(f"0.05 0.10 0.25 rg BT /F1 10.5 Tf 46 {y} Td ({safe}) Tj ET")
                y -= 16
            elif kind == "SEP":
                stream_cmds.append(f"0.75 0.80 0.88 RG 0.8 w 42 {y+6} m 553 {y+6} l S")
                y -= 10
            elif kind == "TH":
                stream_cmds.append(f"0.88 0.92 0.99 rg 42 {y-4} 511 16 re f")
                stream_cmds.append(f"0.06 0.16 0.30 rg BT /F2 9 Tf 46 {y} Td ({safe}) Tj ET")
                y -= 16
            else:
                stream_cmds.append(f"0.12 0.16 0.22 rg BT /F2 8.8 Tf 46 {y} Td ({safe}) Tj ET")
                y -= 13.5
        stream_cmds.append("Q")
        s_bytes = "\n".join(stream_cmds).encode("latin-1", "replace")
        content_obj = f"<< /Length {len(s_bytes)} >>\nstream\n".encode("ascii") + s_bytes + b"\nendstream"
        objects.append(content_obj)
        c_id = len(objects)
        page_obj = f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> /Contents {c_id} 0 R >>".encode("ascii")
        objects.append(page_obj)
        page_ids.append(len(objects))

    kids = " ".join(f"{pid} 0 R" for pid in page_ids)
    objects[1] = f"<< /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >>".encode("ascii")

    buf = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = [0]
    for i, obj in enumerate(objects, 1):
        offsets.append(len(buf))
        buf.extend(f"{i} 0 obj\n".encode("ascii"))
        buf.extend(obj)
        buf.extend(b"\nendobj\n")
    xref_pos = len(buf)
    buf.extend(f"xref\n0 {len(objects)+1}\n".encode("ascii"))
    buf.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        buf.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    buf.extend(f"trailer\n<< /Size {len(objects)+1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF".encode("ascii"))
    return bytes(buf)

def _build_nc_excel_bytes(data: dict) -> bytes:
    import openpyxl
    from openpyxl.styles import Font, PatternFill, Alignment
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Rasch Natija"

    ws.merge_cells("A1:F1")
    ws["A1"] = f"Milliy sertifikat MOCK ({data.get('subj','')}) — Rasch natijasi"
    ws["A1"].font = Font(size=14, bold=True, color="FFFFFF")
    ws["A1"].fill = PatternFill("solid", fgColor="0F294D")
    ws["A1"].alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[1].height = 28

    summary = [
        ("O'quvchi", data.get("studentName", "")),
        ("Maktab", data.get("school", "")),
        ("Fan", data.get("subj", "")),
        ("Daraja", data.get("grade", "")),
        ("Rasch T-ball", data.get("tScore", 0)),
        ("Qobiliyat (θ logit)", data.get("theta", 0)),
        ("Umumiy foiz (%)", data.get("pct", 0)),
        ("Yopiq / Moslashtirish / Ochiq", f"{data.get('cOk',0)}/{data.get('nClosed',32)} | {data.get('mOk',0)}/{data.get('nMatch',3)} | {data.get('oOk',0)}/{data.get('nOpen',10)}"),
        ("Sarflangan vaqt (sekund)", data.get("durSec", 0)),
    ]
    r = 3
    for k, v in summary:
        ws.cell(r, 1, k).font = Font(bold=True)
        ws.cell(r, 2, v)
        r += 1

    r += 1
    headers = ["№", "Turi", "Qiyinlik (b)", "Ajrata olish (a)", "Ball (u)", "Holat"]
    for c_idx, h in enumerate(headers, 1):
        cell = ws.cell(r, c_idx, h)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="2563EB")
        cell.alignment = Alignment(horizontal="center")
    r += 1
    for it in (data.get("items") or []):
        b_val = float(it.get("logitB", 0))
        status = "Ko'rib chiqilsin" if (b_val > 1.8 or b_val < -1.1) else "Optimal"
        row_vals = [it.get("num"), it.get("kind"), b_val, it.get("discrim"), it.get("u"), status]
        for c_idx, val in enumerate(row_vals, 1):
            ws.cell(r, c_idx, val)
        if status != "Optimal":
            ws.cell(r, 6).fill = PatternFill("solid", fgColor="FEF3C7")
        else:
            ws.cell(r, 6).fill = PatternFill("solid", fgColor="DCFCE7")
        r += 1

    for col, w in [("A", 18), ("B", 24), ("C", 16), ("D", 18), ("E", 12), ("F", 20)]:
        ws.column_dimensions[col].width = w

    bio = io.BytesIO()
    wb.save(bio)
    return bio.getvalue()

def _store_nc_export(payload: dict) -> str:
    now = time.time()
    for k in list(_NC_EXPORT_CACHE.keys()):
        if now - _NC_EXPORT_CACHE[k]["ts"] > 1800:
            _NC_EXPORT_CACHE.pop(k, None)
    tok = uuid.uuid4().hex[:14]
    _NC_EXPORT_CACHE[tok] = {"ts": now, "data": payload}
    return tok

def _query_used_questions(limit: int = 20000, platform: str = "") -> dict:
    try:
        conn = _db_connect()
        cur = conn.cursor()
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS used_questions (
                fingerprint TEXT PRIMARY KEY,
                user_id TEXT,
                platform TEXT,
                created_at TEXT
            )
            """
        )
        if platform:
            cur.execute(
                "SELECT fingerprint FROM used_questions WHERE platform = ? ORDER BY rowid DESC LIMIT ?",
                (platform, limit),
            )
        else:
            cur.execute(
                "SELECT fingerprint FROM used_questions ORDER BY rowid DESC LIMIT ?",
                (limit,),
            )
        fps = [r[0] for r in cur.fetchall() if r and r[0]]
        conn.close()
        return {"ok": True, "count": len(fps), "fingerprints": fps}
    except Exception as e:
        return {"ok": False, "error": str(e), "fingerprints": []}


def _claim_used_questions(user_id: str, platform: str, fingerprints: list) -> dict:
    if not isinstance(fingerprints, list):
        return {"ok": False, "error": "fingerprints must be a list"}
    now_s = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    claimed = []
    already_used = []
    try:
        conn = _db_connect()
        cur = conn.cursor()
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS used_questions (
                fingerprint TEXT PRIMARY KEY,
                user_id TEXT,
                platform TEXT,
                created_at TEXT
            )
            """
        )
        for fp in fingerprints[:500]:
            fp_s = str(fp or "").strip()
            if not fp_s:
                continue
            cur.execute(
                "INSERT OR IGNORE INTO used_questions (fingerprint, user_id, platform, created_at) VALUES (?, ?, ?, ?)",
                (fp_s, str(user_id), str(platform), now_s),
            )
            if cur.rowcount > 0:
                claimed.append(fp_s)
            else:
                already_used.append(fp_s)
        conn.commit()
        conn.close()
        return {"ok": True, "claimed": claimed, "already_used": already_used}
    except Exception as e:
        return {"ok": False, "error": str(e), "claimed": claimed, "already_used": already_used}


def _query_user_profile(user_id_raw: str) -> dict:
    """Foydalanuvchi profili va so'nggi test natijalarini qaytaradi."""
    try:
        uid = int(str(user_id_raw).strip())
    except Exception:
        return {"ok": False, "error": "Noto'g'ri user_id", "total_points": 0, "attempts_count": 0, "results": []}
    conn = get_conn()
    cur = conn.cursor()
    cur.execute(
        "SELECT full_name, role, school, subject, class_grade, COALESCE(total_points, 0), COALESCE(attempts_count, 0) FROM users WHERE user_id = ?",
        (uid,),
    )
    u = cur.fetchone()
    cur.execute(
        """
        SELECT category, subject, score, max_score, percent, created_at
        FROM test_results
        WHERE user_id = ?
        ORDER BY id DESC
        LIMIT 30
        """,
        (uid,),
    )
    rows = cur.fetchall()
    conn.close()
    results = [
        {
            "category": r[0] or "",
            "title": r[0] or "Test",
            "subject": r[1] or "-",
            "score": round(float(r[2] or 0), 2),
            "max_score": round(float(r[3] or 100), 2),
            "percent": round(float(r[4] or 0), 1),
            "created_at": r[5] or "",
        }
        for r in rows
    ]
    return {
        "ok": True,
        "found": bool(u),
        "full_name": u[0] if u else "",
        "role": u[1] if u else "",
        "school": u[2] if u else "",
        "subject": u[3] if u else "",
        "class_grade": u[4] if u else "",
        "total_points": round(float(u[5] or 0), 2) if u else 0,
        "attempts_count": int(u[6] or 0) if u else len(results),
        "results": results,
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
            self.send_header("Cache-Control", "no-store, no-cache, must-revalidate, max-age=0")
            self.send_header("Pragma", "no-cache")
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

        if path_only in ("/", "/index.html"):
            if os.path.exists(INDEX_HTML_PATH):
                self._send_html_file(INDEX_HTML_PATH, "index.html fayli bot yonida topilmadi.")
                return
        if path_only in ("/portal", "/portal/", "/portal.html"):
            if os.path.exists(PORTAL_HTML_PATH):
                self._send_html_file(PORTAL_HTML_PATH, "portal.html fayli bot yonida topilmadi.")
                return
        if path_only in ("/teacher", "/teacher/", "/teacher_platform.html"):
            self._send_html_file(TEACHER_HTML_PATH, "teacher_platform.html fayli bot yonida topilmadi.")
            return
        if path_only in ("/director", "/director/", "/director_platform.html"):
            self._send_html_file(DIRECTOR_HTML_PATH, "director_platform.html fayli bot yonida topilmadi.")
            return
        if path_only in ("/intl", "/intl/", "/intl.html"):
            self._send_html_file(INTL_HTML_PATH, "intl.html fayli bot yonida topilmadi.")
            return
        if path_only in ("/monitoring", "/monitoring/", "/monitoring.html"):
            s_tok = (qs.get("session", [""])[0] or "").strip()
            sess = get_monitoring_session(s_tok) if s_tok else None
            if not sess or not sess["active"] or sess["remaining"] <= 0:
                reason = (
                    "Ushbu sinf monitoring havolasi bo‘yicha 30 nafar o‘quvchi limiti to‘lgan."
                    if (sess and sess["remaining"] <= 0)
                    else "Bir vaqtning o‘zida 20–30 nafargacha o‘quvchilarga monitoring testini ishlatish huquqi faqat tuman adminiga berilgan."
                )
                blocked_html = f"""<!DOCTYPE html>
<html lang="uz"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1.0">
<title>Ruxsat cheklangan — Monitoring Test</title>
<style>body{{font-family:system-ui,-apple-system,sans-serif;background:#f1f5f9;display:flex;align-items:center;justify-content:center;min-height:100vh;padding:20px;margin:0;}}
.box{{max-width:480px;background:#fff;border:1px solid #cbd5e1;border-radius:16px;padding:24px;text-align:center;box-shadow:0 10px 26px rgba(15,23,42,.08);}}
h2{{color:#0f294d;margin:0 0 10px;font-size:20px;}}p{{color:#334155;font-size:14.5px;line-height:1.55;margin:0 0 14px;}}
a{{display:inline-block;background:#0369a1;color:#fff;text-decoration:none;padding:11px 18px;border-radius:10px;font-weight:700;font-size:14px;}}</style>
</head><body><div class="box"><h2>🔒 Admin havolasi talab qilinadi</h2>
<p>{reason}</p>
<p>Agar siz platformadan ro‘yxatdan o‘tgan o‘quvchi bo‘lsangiz, shaxsiy monitoring testini portalning <strong>«O‘quvchiman»</strong> bo‘limida xohlagan vaqtda ishlashingiz mumkin.</p>
<a href="/portal">🏠 Portalga qaytish</a></div></body></html>""".encode("utf-8")
                self.send_response(403)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(blocked_html)))
                self.end_headers()
                self.wfile.write(blocked_html)
                return
            self._send_html_file(MONITORING_HTML_PATH, "monitoring.html fayli bot yonida topilmadi.")
            return
        if path_only == "/api/monitoring-session":
            s_tok = (qs.get("session", [""])[0] or "").strip()
            sess = get_monitoring_session(s_tok)
            if not sess:
                self._send_json({"ok": False, "error": "invalid_session"}, 404)
                return
            self._send_json({"ok": True, **sess})
            return
        if path_only == "/api/attestation-data":
            self._send_json(get_attestation_data())
            return
        if path_only == "/api/results":
            school = (qs.get("school", [""])[0] or "").strip()
            self._send_json(_query_school_results(school))
            return
        if path_only == "/api/leaderboard":
            self._send_json(_query_leaderboard())
            return
        if path_only == "/api/is-admin":
            uid_s = (qs.get("user_id", ["0"])[0] or "0").strip()
            try:
                is_adm = _is_admin_user(int(uid_s))
            except Exception:
                is_adm = False
            self._send_json({"ok": True, "is_admin": is_adm})
            return
        if path_only == "/api/profile":
            uid = (qs.get("user_id", [""])[0] or "").strip()
            self._send_json(_query_user_profile(uid))
            return
        if path_only.startswith("/api/download-nc/"):
            fname = path_only.split("/api/download-nc/", 1)[1]
            if "." in fname:
                tok, ext = fname.rsplit(".", 1)
                entry = _NC_EXPORT_CACHE.get(tok)
                if not entry:
                    self._send_json({"ok": False, "error": "Eksport muddati tugagan. Qayta bosing."}, 404)
                    return
                data = entry["data"]
                safe_subj = "".join(c for c in str(data.get("subj", "MOCK")) if c.isalnum() or c in "_-") or "MOCK"
                if ext == "xlsx":
                    blob = _build_nc_excel_bytes(data)
                    self.send_response(200)
                    self._send_cors()
                    self.send_header("Content-Type", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
                    self.send_header("Content-Disposition", f'attachment; filename="Milliy_sertifikat_{safe_subj}.xlsx"')
                    self.send_header("Content-Length", str(len(blob)))
                    self.end_headers()
                    self.wfile.write(blob)
                    return
                if ext == "pdf":
                    blob = _build_nc_pdf_bytes(data)
                    self.send_response(200)
                    self._send_cors()
                    self.send_header("Content-Type", "application/pdf")
                    self.send_header("Content-Disposition", f'attachment; filename="Milliy_sertifikat_{safe_subj}.pdf"')
                    self.send_header("Content-Length", str(len(blob)))
                    self.end_headers()
                    self.wfile.write(blob)
                    return

        if path_only == "/api/used-questions":
            plat = (qs.get("platform", [""])[0] or "").strip()
            self._send_json(_query_used_questions(platform=plat))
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
            upsert_user(user_id, full_name, role, school, subject, "-", str(payload.get("tg_username", "")).strip())
            self._send_json({"ok": True, "user_id": user_id})
            return

        if path_only == "/api/prepare-nc-export":
            tok = _store_nc_export(payload)
            self._send_json({
                "ok": True,
                "token": tok,
                "excel_url": f"/api/download-nc/{tok}.xlsx",
                "pdf_url": f"/api/download-nc/{tok}.pdf",
            })
            return

        if path_only == "/api/claim-questions":
            uid = str(payload.get("user_id", "")).strip()
            plat = str(payload.get("platform", "portal")).strip()
            fps = payload.get("fingerprints", [])
            self._send_json(_claim_used_questions(uid, plat, fps))
            return

        if path_only == "/api/save-result":
            tg_username = str(payload.get("tg_username", "")).strip().lstrip("@")
            raw_full_name = str(payload.get("full_name", "Foydalanuvchi")).strip()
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

            full_name = _display_name_for_admin(user_id, raw_full_name, tg_username)
            if not get_user(user_id):
                upsert_user(user_id, full_name, role, school, subject, "-", str(payload.get("tg_username", "")).strip())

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
            s_tok_post = str(payload.get("session_token", "")).strip()
            if category == "monitoring" and s_tok_post:
                increment_monitoring_session(s_tok_post)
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
            tg_username TEXT DEFAULT '',
            tg_link TEXT DEFAULT '',
            created_at TEXT
        )
        """
    )
    cur.execute("PRAGMA table_info(users)")
    _u_cols = {row[1] for row in cur.fetchall()}
    if "tg_username" not in _u_cols:
        cur.execute("ALTER TABLE users ADD COLUMN tg_username TEXT DEFAULT ''")
    if "tg_link" not in _u_cols:
        cur.execute("ALTER TABLE users ADD COLUMN tg_link TEXT DEFAULT ''")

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

    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS monitoring_sessions (
            token TEXT PRIMARY KEY,
            created_by INTEGER,
            max_students INTEGER DEFAULT 30,
            used_count INTEGER DEFAULT 0,
            active INTEGER DEFAULT 1,
            created_at TEXT
        )
        """
    )

    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS used_questions (
            fingerprint TEXT PRIMARY KEY,
            user_id TEXT,
            platform TEXT,
            created_at TEXT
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


def create_monitoring_session(admin_id: int, max_students: int = 30) -> str:
    token = uuid.uuid4().hex[:12]
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO monitoring_sessions (token, created_by, max_students, used_count, active, created_at) VALUES (?, ?, ?, 0, 1, ?)",
        (token, int(admin_id or 0), int(max_students), datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
    )
    conn.commit()
    conn.close()
    return token


def get_monitoring_session(token: str):
    t = str(token or "").strip()
    if not t:
        return None
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute("SELECT token, max_students, used_count, active, created_at FROM monitoring_sessions WHERE token = ?", (t,))
    row = cur.fetchone()
    conn.close()
    if not row:
        return None
    max_s = int(row[1] or 30)
    used_c = int(row[2] or 0)
    active = bool(row[3])
    return {
        "token": row[0],
        "max_students": max_s,
        "used_count": used_c,
        "active": active,
        "remaining": max(0, max_s - used_c),
        "created_at": row[4] or "",
    }


def increment_monitoring_session(token: str):
    t = str(token or "").strip()
    if not t:
        return
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute(
        "UPDATE monitoring_sessions SET used_count = used_count + 1 WHERE token = ? AND active = 1",
        (t,),
    )
    conn.commit()
    conn.close()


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


def upsert_user(user_id: int, full_name: str, role: str, school: str, subject: str, class_grade: str = "-", tg_username: str = ""):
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
    """Asosiy menyuda faqat Karmana tumani ta'lim sifatini oshirish portali va (admin uchun) Admin tugmasi qoladi."""
    portal_url = get_portal_webapp_url()
    portal_btn = (
        KeyboardButton(text="✨ Karmana tumani ta'lim sifatini oshirish portali", web_app=WebAppInfo(url=(portal_url + ("&" if "?" in portal_url else "?") + "admin=1") if _is_admin_user(user_id) else portal_url))
        if portal_url.startswith("https://")
        else KeyboardButton(text="✨ Karmana tumani ta'lim sifatini oshirish portali")
    )
    rows = [[portal_btn]]
    if _is_admin_user(user_id):
        rows.append([KeyboardButton(text="🛡 Admin")])
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)


def admin_panel_keyboard() -> ReplyKeyboardMarkup:
    """Admin nazorat paneli klaviaturasini qaytaradi."""
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="📊 Barcha Statistika (Admin)"), KeyboardButton(text="🤖 SI Tahlil (Admin)")],
            [KeyboardButton(text="📊 Excel Hisobot (Admin)"), KeyboardButton(text="🏫 1-33 Maktablar Reytingi")],
            [KeyboardButton(text="📘 Sinf monitoring havolasi (30 o‘quvchi)")],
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

    await message.answer(
        "✨ <b>Karmana Ta'lim — Karmana tumani ta'lim sifatini oshirish portaliga xush kelibsiz!</b>\n\n"
        "Barcha bo'limlar (O'quvchiman, O'qituvchiman, Maktab direktoriman, TOP-10 Liderlar, Profilim, 2026 Attestatsiya natijalari) "
        "<b>✨ Karmana tumani ta'lim sifatini oshirish portali</b> tugmasi orqali ochiladi.\n"
        "Portal ochilgach, birinchi o'rinda tezkor ro'yxatdan o'tasiz (telefon raqami va hudud talab qilinmaydi).",
        parse_mode="HTML",
        reply_markup=main_menu_keyboard(uid),
    )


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


@dp.message(F.text == "📘 Sinf monitoring havolasi (30 o‘quvchi)")
async def admin_create_monitoring_link(message: Message):
    if not _is_admin(message):
        await message.answer("⛔ Ushbu bo‘lim faqat administrator uchun.")
        return

    token = create_monitoring_session(message.from_user.id, max_students=30)
    base_url = (
        os.environ.get("WEBAPP_BASE_URL", "").strip().rstrip("/")
        or os.environ.get("RENDER_EXTERNAL_URL", "").strip().rstrip("/")
    )
    if base_url:
        link = f"{base_url}/monitoring?session={token}"
        body = (
            "📘 <b>Sinf monitoring havolasi tayyor (faqat Admin uchun)</b>\n\n"
            f"🔗 <code>{esc(link)}</code>\n\n"
            "• Bir vaqtning o‘zida <b>30 nafargacha</b> o‘quvchi Telegram akkauntsiz test ishlashi mumkin.\n"
            "• Har bir o‘quvchi o‘z F.I.Sh., maktabi, sinfi va fanini tanlab mustaqil topshiradi.\n"
            "• 30 ta natija saqlangach havola avtomatik yopiladi."
        )
    else:
        body = (
            "📘 <b>Sinf monitoring sessiyasi yaratildi</b>\n\n"
            f"Sessiya kodi: <code>{esc(token)}</code>\n"
            "Serverda <code>WEBAPP_BASE_URL</code> yoki <code>RENDER_EXTERNAL_URL</code> sozlangach, havola ko‘rinishi:\n"
            f"<code>https://&lt;saytingiz&gt;/monitoring?session={esc(token)}</code>"
        )
    await message.answer(body, parse_mode="HTML", reply_markup=admin_panel_keyboard())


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




@dp.message(F.text == "✨ Karmana tumani ta'lim sifatini oshirish portali")
async def open_portal_fallback(message: Message):
    portal_url = get_portal_webapp_url()
    if portal_url.startswith("https://"):
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="✨ Portalni ochish", web_app=WebAppInfo(url=portal_url))]
        ])
        await message.answer("Quyidagi tugma orqali Karmana tumani ta'lim sifatini oshirish portalini oching:", reply_markup=kb)
    else:
        await message.answer(
            "ℹ️ Portal WebApp manzili hali sozlanmagan.\n"
            "Serverda <code>WEBAPP_BASE_URL</code> (yoki <code>PORTAL_WEBAPP_URL</code> / <code>RENDER_EXTERNAL_URL</code>) "
            "muhit o'zgaruvchisini <code>https://...</code> formatida kiriting.",
            parse_mode="HTML",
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
    