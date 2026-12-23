"""Operational limits are separate from frozen task/model settings."""
import os

def number(name,default,low,high):
    try:value=float(os.getenv(name,str(default)))
    except ValueError:value=default
    return max(low,min(high,value))

def limits():
    return dict(polls=int(number('STATUS_CONCURRENCY',2,1,10)),
        texts=int(number('TEXT_CONCURRENCY',3,1,6)),
        results=int(number('RESULT_CONCURRENCY',2,1,4)),
        interval=number('WORKER_INTERVAL',.25,.05,5),
        poll_gap=number('STATUS_REQUEST_GAP',1,0,60),
        poll_timeout=number('STATUS_TIMEOUT',15,1,60))
