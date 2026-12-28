-- 本地开发专用：为观澜准备独立的 guanlan 角色与数据库，供 guanlan/.env 使用。
-- 仅在全新数据卷首次初始化时执行；已有数据卷不会重复运行，需手工执行等价 SQL。
-- 账号与密码仅用于本机回环地址，不能用于共享或生产部署。
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'guanlan') THEN
    EXECUTE 'CREATE ROLE guanlan LOGIN PASSWORD ' || quote_literal('guanlan');
  ELSE
    EXECUTE 'ALTER ROLE guanlan WITH LOGIN PASSWORD ' || quote_literal('guanlan');
  END IF;
END
$$;

SELECT 'CREATE DATABASE guanlan OWNER guanlan'
WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = 'guanlan')\gexec

ALTER DATABASE guanlan OWNER TO guanlan;
