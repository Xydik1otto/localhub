#!/bin/bash
# LocalHub starter — запускається через cron @reboot або вручну
cd $HOME/localhub
exec ./venv/bin/python main.py >> $HOME/localhub/data/localhub.log 2>&1
