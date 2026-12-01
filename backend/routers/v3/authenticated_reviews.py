"""Cookie-authenticated, loopback-only review API."""
import os
from typing import Annotated, Literal
from uuid import UUID
from fastapi import APIRouter, Depends, HTTPException, Request, Response, Query
from pydantic import BaseModel, ConfigDict, Field
from .product_workspace import local_store, store_call, Store
from ...services.review_auth import ReviewAuth, AuthError
from ...services.review_tasks import ReviewTasks

def prevent_cache(response: Response):
    response.headers['Cache-Control'] = 'no-store'


router=APIRouter(prefix='/api/v3/trade/workspace',tags=['Authenticated Reviews'], dependencies=[Depends(prevent_cache)])
COOKIE='haven_review_session'


def auth_call(fn,*args,**kwargs):
    try: return store_call(fn,*args,**kwargs)
    except AuthError as error: raise HTTPException(error.status,error.message) from error


def enabled():
    if os.getenv('HAVEN_REVIEW_ACCOUNTS')!='1': raise HTTPException(503,'Review accounts are not enabled.')


def require_actor(request:Request,store:Store):
    enabled()
    actor=auth_call(ReviewAuth(store).session_user,request.cookies.get(COOKIE))
    if actor is None: raise HTTPException(401,'Sign in to review.')
    return actor

Actor=Annotated[dict,Depends(require_actor)]


class Body(BaseModel): model_config=ConfigDict(extra='forbid')
class Login(Body):
    username:str=Field(min_length=1,max_length=64)
    password:str=Field(min_length=1,max_length=512)
class NewUser(Login):
    display_name:str=Field(min_length=1,max_length=120)
    role:Literal['admin','reviewer','viewer']
class PasswordChange(Body):
    current_password:str=Field(min_length=1,max_length=512)
    new_password:str=Field(min_length=12,max_length=512)
class PasswordReset(Body):
    new_password:str=Field(min_length=12,max_length=512)
class AccountState(Body):
    active:bool=Field(strict=True)
class NewTask(Body):
    snapshot_id:UUID
    question:str=Field(min_length=1,max_length=4000)
class Assignment(Body):
    assignee_id:UUID
    expected_revision:int=Field(ge=1,strict=True)
    note:str=Field(default='',max_length=4000)
class Event(Body):
    expected_revision:int=Field(ge=1,strict=True)
    status:Literal['OPEN','ASSIGNED','IN_REVIEW','NEEDS_MORE_INFO','RESOLVED','REOPENED','SUPERSEDED']
    note:str=Field(min_length=1,max_length=4000)
    materials:list[dict]=Field(default_factory=list,max_length=20)


@router.get('/auth/status')
def status(request:Request):
    if os.getenv('HAVEN_REVIEW_ACCOUNTS')!='1': return {'enabled':False,'bootstrap_required':False,'user':None}
    store=local_store(request)
    auth=ReviewAuth(store)
    return {'enabled':True,'bootstrap_required':not auth_call(auth.has_admin),'user':auth_call(auth.session_user,request.cookies.get(COOKIE))}


@router.post('/auth/login')
def login(body:Login,response:Response,store:Store):
    enabled()
    user,token=auth_call(ReviewAuth(store).login,body.username,body.password)
    response.set_cookie(COOKIE,token,max_age=8*60*60,httponly=True,samesite='strict',path='/api/v3/trade/workspace',secure=False)
    response.headers['Cache-Control']='no-store'
    return {'user':user}


@router.post('/auth/logout')
def logout(request:Request,response:Response,store:Store):
    enabled()
    auth_call(ReviewAuth(store).logout,request.cookies.get(COOKIE))
    response.delete_cookie(COOKIE,path='/api/v3/trade/workspace',httponly=True,samesite='strict')
    return {'ok':True}


@router.get('/auth/users')
def users(actor:Actor,store:Store): return {'users':auth_call(ReviewAuth(store).list_users,actor)}


@router.post('/auth/users')
def create_user(body:NewUser,actor:Actor,store:Store):
    return auth_call(ReviewAuth(store).create_user,actor,body.username,body.display_name,body.password,body.role)


@router.post('/auth/password')
def change_password(body:PasswordChange,actor:Actor,store:Store,response:Response):
    result=auth_call(ReviewAuth(store).change_password,actor,body.current_password,body.new_password)
    response.delete_cookie(COOKIE,path='/api/v3/trade/workspace',httponly=True,samesite='strict')
    return result


@router.patch('/auth/users/{user_id}')
def account_state(user_id:UUID,body:AccountState,actor:Actor,store:Store):
    return auth_call(ReviewAuth(store).set_active,actor,str(user_id),body.active)


@router.post('/auth/users/{user_id}/reset-password')
def reset_password(user_id:UUID,body:PasswordReset,actor:Actor,store:Store):
    return auth_call(ReviewAuth(store).reset_password,actor,str(user_id),body.new_password)


@router.get('/auth/security-events')
def security_events(actor:Actor,store:Store,limit:int=Query(50,ge=1,le=100),offset:int=Query(0,ge=0)):
    return {'events':auth_call(ReviewAuth(store).security_events,actor,limit,offset)}


@router.get('/review-tasks')
def tasks(actor:Actor,store:Store,limit:int=Query(100,ge=1,le=500),offset:int=Query(0,ge=0)):
    return {'tasks':auth_call(ReviewTasks(store).list,actor,limit,offset)}


@router.post('/review-tasks')
def create_task(body:NewTask,actor:Actor,store:Store): return auth_call(ReviewTasks(store).create,actor,str(body.snapshot_id),body.question)


@router.get('/review-tasks/{task_id}')
def task(task_id:UUID,actor:Actor,store:Store): return auth_call(ReviewTasks(store).get,actor,str(task_id))


@router.post('/review-tasks/{task_id}/assign')
def assign(task_id:UUID,body:Assignment,actor:Actor,store:Store):
    return auth_call(ReviewTasks(store).assign,actor,str(task_id),str(body.assignee_id),body.expected_revision,body.note)


@router.post('/review-tasks/{task_id}/events')
def event(task_id:UUID,body:Event,actor:Actor,store:Store):
    return auth_call(ReviewTasks(store).append,actor,str(task_id),body.expected_revision,body.status,body.note,body.materials)
